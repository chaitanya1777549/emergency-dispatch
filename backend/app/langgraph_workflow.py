from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any, Dict, List, Optional, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from .ai_intake import enrich_and_fuse_reports, transcribe_batch_parallel
from .ap_geocoder import haversine_km
from .models import (
    DispatchPlan,
    Incident,
    PipelineStepTiming,
    RawCallerReport,
    ResourceUnit,
    UrgencyWeights,
)
from .routing import router
from .solver_cpsat import solve_cpsat
from .solver_greedy import solve_greedy
from .urgency import rank_incidents


class DispatchGraphState(TypedDict):
    operation: str
    audio_files: List[Dict[str, Any]]
    raw_reports: List[Dict[str, Any]]
    incidents: List[Dict[str, Any]]
    resources: List[Dict[str, Any]]
    weights: Dict[str, float]
    solver_mode: str
    plan_version: int
    prev_plan: Optional[Dict[str, Any]]
    prev_incidents: Optional[List[Dict[str, Any]]]
    pipeline_trace: List[Dict[str, Any]]
    plan: Optional[Dict[str, Any]]


def _node_transcribe_audio(gstate: DispatchGraphState) -> Dict[str, Any]:
    trace = list(gstate.get("pipeline_trace", []))
    audio_files = gstate.get("audio_files", [])
    raw_reports = list(gstate.get("raw_reports", []))

    if not audio_files:
        return {"pipeline_trace": trace, "raw_reports": raw_reports}

    t0 = time.perf_counter()
    pairs = [(af["filename"], af["bytes_data"]) for af in audio_files]
    transcripts = transcribe_batch_parallel(pairs)
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    engines = set()
    for idx, (af, (text, eng)) in enumerate(zip(audio_files, transcripts)):
        engines.add(eng)
        raw_reports.append(
            RawCallerReport(
                report_id=af.get("report_id", f"AUD-{int(time.time())}-{idx+1}"),
                caller_text=text,
                lat=af.get("lat"),
                lon=af.get("lon"),
                timestamp_iso=af["timestamp_iso"],
                audio_filename=af["filename"],
                audio_url=af["audio_url"],
                source_channel=af.get("source_channel", "AUDIO_WHISPER"),
                device_id=af.get("device_id"),
            ).model_dump()
        )

    eng_label = ", ".join(sorted(engines))
    status = "FALLBACK" if "Fallback" in eng_label else "OK"
    trace.append(
        PipelineStepTiming(
            step="1. Audio Transcription",
            engine=eng_label,
            duration_ms=dt_ms,
            status=status,  # type: ignore[arg-type]
            detail=f"Transcribed {len(audio_files)} recording(s) in parallel.",
        ).model_dump()
    )
    return {"raw_reports": raw_reports, "pipeline_trace": trace}


def _node_fuse_and_geocode(gstate: DispatchGraphState) -> Dict[str, Any]:
    trace = list(gstate.get("pipeline_trace", []))
    raw_dicts = gstate.get("raw_reports", [])
    incidents = [Incident(**i) for i in gstate.get("incidents", [])]

    if not raw_dicts:
        return {"incidents": [i.model_dump() for i in incidents], "pipeline_trace": trace}

    t0 = time.perf_counter()
    raw_objs = [RawCallerReport(**r) for r in raw_dicts]
    fused_objs, triage_eng, sim_eng = enrich_and_fuse_reports(raw_objs)

    merged_into_existing = 0
    created_new = 0
    offset = len(incidents) + 400

    for new_inc in fused_objs:
        # Cross-batch deduplication: only merge into an OPEN incident awaiting dispatch
        # so new reports never silently disappear into an already-DISPATCHED/RESOLVED incident.
        matched_existing: Optional[Incident] = None
        for ex in incidents:
            if ex.status != "OPEN":
                continue
            dist_km = haversine_km(ex.lat, ex.lon, new_inc.lat, new_inc.lon)
            same_cat = ex.incident_type == new_inc.incident_type
            sev_close = abs(ex.base_severity - new_inc.base_severity) <= 0.25
            if dist_km <= 0.65 and (same_cat or sev_close):
                try:
                    t_ex = datetime.fromisoformat(ex.timestamp_iso.replace("Z", "+00:00"))
                    t_nw = datetime.fromisoformat(new_inc.timestamp_iso.replace("Z", "+00:00"))
                    dt_sec = abs((t_nw - t_ex).total_seconds())
                except ValueError:
                    dt_sec = 0.0
                if dt_sec <= 1800.0:
                    matched_existing = ex
                    break

        if matched_existing is not None:
            merged_into_existing += 1
            matched_existing.report_count += new_inc.report_count
            for txt in new_inc.fused_texts:
                if txt not in matched_existing.fused_texts:
                    matched_existing.fused_texts.append(txt)
            matched_existing.fused_reports.extend(new_inc.fused_reports)
            matched_existing.people_affected = max(matched_existing.people_affected, new_inc.people_affected)
            matched_existing.vulnerable_site = matched_existing.vulnerable_site or new_inc.vulnerable_site
            matched_existing.vulnerable_reason = matched_existing.vulnerable_reason or new_inc.vulnerable_reason
            matched_existing.escalation_risk = max(matched_existing.escalation_risk, new_inc.escalation_risk)
            matched_existing.required_capacity = max(matched_existing.required_capacity, new_inc.required_capacity)
        else:
            new_inc.id = f"AP-INC-{offset + created_new}"
            created_new += 1
            incidents.append(new_inc)

    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    status = "FALLBACK" if "Fallback" in sim_eng or "Fallback" in triage_eng else "OK"
    trace.append(
        PipelineStepTiming(
            step="2. Triage, Geocode & Hybrid Fusion",
            engine=f"{triage_eng} | {sim_eng}",
            duration_ms=dt_ms,
            status=status,  # type: ignore[arg-type]
            detail=(
                f"Processed {len(raw_objs)} report(s): {created_new} new incident(s), "
                f"{merged_into_existing} merged into active incident(s)."
            ),
        ).model_dump()
    )
    return {"incidents": [i.model_dump() for i in incidents], "pipeline_trace": trace}


def _node_score_urgency(gstate: DispatchGraphState) -> Dict[str, Any]:
    trace = list(gstate.get("pipeline_trace", []))
    t0 = time.perf_counter()
    inc_objs = [Incident(**i) for i in gstate["incidents"]]
    weights_obj = UrgencyWeights(**gstate["weights"])
    ranked = rank_incidents(inc_objs, weights_obj)
    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    trace.append(
        PipelineStepTiming(
            step="3. Weighted Urgency Ranking",
            engine="5-Factor Normalized Scorer",
            duration_ms=dt_ms,
            status="OK",
            detail=f"Scored and ranked {len([i for i in ranked if i.status == 'OPEN'])} active incident(s).",
        ).model_dump()
    )
    return {
        "incidents": [i.model_dump() for i in ranked],
        "pipeline_trace": trace,
    }


def _node_solve_and_diff(gstate: DispatchGraphState) -> Dict[str, Any]:
    trace = list(gstate.get("pipeline_trace", []))
    inc_objs = [Incident(**i) for i in gstate["incidents"]]
    res_objs = [ResourceUnit(**r) for r in gstate["resources"]]
    weights_obj = UrgencyWeights(**gstate["weights"])
    norm_w = weights_obj.normalized()

    prev_plan = DispatchPlan(**gstate["prev_plan"]) if gstate.get("prev_plan") else None
    prev_incs = [Incident(**i) for i in gstate["prev_incidents"]] if gstate.get("prev_incidents") else None

    if gstate.get("solver_mode") == "GREEDY":
        plan = solve_greedy(
            inc_objs,
            res_objs,
            router,
            norm_w,
            plan_version=gstate["plan_version"],
            prev_plan=prev_plan,
            prev_incidents=prev_incs,
        )
        solver_name = "Greedy Nearest-Unit Baseline"
    else:
        plan = solve_cpsat(
            inc_objs,
            res_objs,
            router,
            norm_w,
            plan_version=gstate["plan_version"],
            prev_plan=prev_plan,
            prev_incidents=prev_incs,
        )
        solver_name = "OR-Tools CP-SAT + OSMnx Graph"

    trace.append(
        PipelineStepTiming(
            step="4. Constraint Solve & Revision Diff",
            engine=solver_name,
            duration_ms=plan.solve_time_ms,
            status="OK",
            detail=f"{len(plan.allocations)} allocation(s), {len(plan.relocations)} standby move(s), {len(plan.diff_from_previous)} diff(s).",
        ).model_dump()
    )
    trace.append(
        PipelineStepTiming(
            step="5. Human Dispatcher Gate",
            engine="LangGraph interrupt_before Checkpoint",
            duration_ms=0.0,
            status="PAUSED_FOR_HUMAN",
            detail="Paused awaiting human Approve / Override / Hold before real deployment.",
        ).model_dump()
    )

    total_ms = round(sum(t["duration_ms"] for t in trace), 2)
    plan.pipeline_trace = [PipelineStepTiming(**t) for t in trace]
    plan.total_pipeline_ms = total_ms
    plan.langgraph_thread_id = f"ap-dispatch-v{gstate['plan_version']}"

    return {
        "plan": plan.model_dump(),
        "pipeline_trace": trace,
    }


def _node_human_approval_gate(gstate: DispatchGraphState) -> Dict[str, Any]:
    # Execution resumes here once dispatcher confirms human decision
    return {}


class LangGraphDispatchEngine:
    def __init__(self) -> None:
        self.checkpointer = MemorySaver()
        builder = StateGraph(DispatchGraphState)
        builder.add_node("transcribe_audio", _node_transcribe_audio)
        builder.add_node("fuse_and_geocode", _node_fuse_and_geocode)
        builder.add_node("score_urgency", _node_score_urgency)
        builder.add_node("solve_and_diff", _node_solve_and_diff)
        builder.add_node("human_approval_gate", _node_human_approval_gate)

        builder.set_entry_point("transcribe_audio")
        builder.add_edge("transcribe_audio", "fuse_and_geocode")
        builder.add_edge("fuse_and_geocode", "score_urgency")
        builder.add_edge("score_urgency", "solve_and_diff")
        builder.add_edge("solve_and_diff", "human_approval_gate")
        builder.add_edge("human_approval_gate", END)

        # Pause cleanly before human_approval_gate (Requirement 06)
        self.graph = builder.compile(
            checkpointer=self.checkpointer,
            interrupt_before=["human_approval_gate"],
        )

    def run_pipeline(
        self,
        operation: str,
        incidents: List[Incident],
        resources: List[ResourceUnit],
        weights: UrgencyWeights,
        solver_mode: str,
        plan_version: int,
        prev_plan: Optional[DispatchPlan] = None,
        prev_incidents: Optional[List[Incident]] = None,
        audio_files: Optional[List[Dict[str, Any]]] = None,
        raw_reports: Optional[List[RawCallerReport]] = None,
    ) -> tuple[List[Incident], DispatchPlan]:
        thread_id = f"ap-dispatch-v{plan_version}"
        initial_state: DispatchGraphState = {
            "operation": operation,
            "audio_files": audio_files or [],
            "raw_reports": [r.model_dump() for r in (raw_reports or [])],
            "incidents": [i.model_dump() for i in incidents],
            "resources": [r.model_dump() for r in resources],
            "weights": weights.model_dump(),
            "solver_mode": solver_mode,
            "plan_version": plan_version,
            "prev_plan": prev_plan.model_dump() if prev_plan else None,
            "prev_incidents": [i.model_dump() for i in prev_incidents] if prev_incidents else None,
            "pipeline_trace": [],
            "plan": None,
        }
        result = self.graph.invoke(
            initial_state,
            config={"configurable": {"thread_id": thread_id}},
        )
        out_incidents = [Incident(**i) for i in result["incidents"]]
        out_plan = DispatchPlan(**result["plan"])
        return out_incidents, out_plan

    def resume_after_human_decision(self, plan_version: int) -> None:
        thread_id = f"ap-dispatch-v{plan_version}"
        try:
            self.graph.invoke(None, config={"configurable": {"thread_id": thread_id}})
        except Exception:
            pass


lg_engine = LangGraphDispatchEngine()
