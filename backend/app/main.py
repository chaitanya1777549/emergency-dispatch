from __future__ import annotations

import asyncio
import os
import socket
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .ap_geocoder import assign_ap_zone, gazetteer
from .auth import (
    APP_NAME,
    create_access_token,
    decode_access_token,
    optional_commander,
    register_commander_account,
    require_commander,
    require_commander_or_query,
    verify_commander_credentials,
)
from .data_loader import get_ap_scenario_catalog, load_ap_scenario, parse_uploaded_csv_or_json
from .db import db_store
from .langgraph_workflow import lg_engine
from .models import (
    AddIncidentRequest,
    AuditLogEntry,
    DispatchPlan,
    HumanDecisionRequest,
    Incident,
    RawCallerReport,
    ResourceUnit,
    ToggleResourceRequest,
    UrgencyWeights,
)
from .routing import router
from .solver_greedy import solve_greedy
from .urgency import get_weight_documentation


AUDIO_UPLOAD_DIR = Path(__file__).resolve().parent.parent / "data" / "audio_uploads"
AUDIO_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title="Rakshak-108 — AP Emergency Intelligence & Constraint-Based Dispatch (Visakhapatnam & Vizianagaram)",
    version="2.1.0",
)

app.add_middleware(GZipMiddleware, minimum_size=800)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConnectionManager:
    def __init__(self) -> None:
        self.active: List[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast_json(self, payload: Dict) -> None:
        dead: List[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


ws_manager = ConnectionManager()


class AppState:
    def __init__(self) -> None:
        self.scenario_id: str = "vizag_vzm_surge"
        self.scenario_note: str = ""
        self.weights: UrgencyWeights = UrgencyWeights()
        self.solver_mode: Literal["CPSAT", "GREEDY"] = "CPSAT"
        self.incidents: List[Incident] = []
        self.resources: List[ResourceUnit] = []
        self.plan_version: int = 0
        self.current_plan: Optional[DispatchPlan] = None
        self.active_missions: List[Dict] = []
        self.comparison_greedy_plan: Optional[DispatchPlan] = None
        self.audit_log: List[AuditLogEntry] = []
        if not self.restore_from_db():
            self.load("vizag_vzm_surge", persist=True, commit_baseline=True)

    def restore_from_db(self) -> bool:
        saved = db_store.load_state()
        if not saved:
            return False
        self.scenario_id = saved["scenario_id"]
        self.scenario_note = saved["scenario_note"]
        self.solver_mode = saved["solver_mode"]
        self.plan_version = saved["plan_version"]
        self.weights = saved["weights"]
        self.current_plan = saved["current_plan"]
        self.incidents = saved["incidents"]
        self.resources = saved["resources"]
        self.active_missions = saved["active_missions"]
        self.audit_log = saved["audit_log"]
        self.comparison_greedy_plan = solve_greedy(
            self.incidents,
            self.resources,
            router,
            self.weights.normalized(),
            plan_version=self.plan_version,
        )
        return True

    def persist(self) -> bool:
        return db_store.save_state(
            scenario_id=self.scenario_id,
            scenario_note=self.scenario_note,
            solver_mode=self.solver_mode,
            plan_version=self.plan_version,
            weights=self.weights,
            current_plan=self.current_plan,
            incidents=self.incidents,
            resources=self.resources,
            active_missions=self.active_missions,
            audit_log=self.audit_log,
        )

    def snapshot_for_persist(self) -> Dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "scenario_note": self.scenario_note,
            "solver_mode": self.solver_mode,
            "plan_version": self.plan_version,
            "weights": self.weights.model_copy(deep=True),
            "current_plan": self.current_plan.model_copy(deep=True) if self.current_plan else None,
            "incidents": [i.model_copy(deep=True) for i in self.incidents],
            "resources": [r.model_copy(deep=True) for r in self.resources],
            "active_missions": [dict(m) for m in self.active_missions],
            "audit_log": [a.model_copy(deep=True) for a in self.audit_log[-80:]],
        }

    def load(self, scenario_id: str, persist: bool = False, commit_baseline: bool = False) -> None:
        incidents, resources, note = load_ap_scenario(scenario_id)
        self.scenario_id = scenario_id
        self.scenario_note = note
        self.weights = UrgencyWeights()
        self.solver_mode = "CPSAT"
        self.incidents = incidents
        self.resources = resources
        self.plan_version = 0
        self.current_plan = None
        self.active_missions = []
        self.audit_log = [
            AuditLogEntry(
                timestamp=datetime.now(timezone.utc).isoformat(),
                plan_version=1,
                action="SCENARIO_LOADED",
                dispatcher_name="System",
                note=f"Loaded '{scenario_id}': {note}",
            )
        ]
        self.recalculate(operation="SCENARIO_LOAD", prev_plan=None, prev_incidents=None)

        if commit_baseline and self.current_plan and self.current_plan.allocations:
            now_iso = datetime.now(timezone.utc).isoformat()
            committed_inc_ids = set()
            for alloc in self.current_plan.allocations:
                alloc.approval_status = "APPROVED"
                alloc.approved_by = "Baseline Ops"
                alloc.human_note = "Pre-existing active dispatch"
                unit = next((u for u in self.resources if u.id == alloc.unit_id), None)
                if unit:
                    unit.status = "DISPATCHED"
                    unit.unavailable_reason = f"En route to {alloc.incident_title}"
                mission_dict = alloc.model_dump()
                mission_dict["dispatched_at"] = now_iso
                self.active_missions.append(mission_dict)
                committed_inc_ids.add(alloc.incident_id)
            for inc in self.incidents:
                if inc.id in committed_inc_ids:
                    inc.status = "DISPATCHED"
            self.current_plan.allocations = []
            self.current_plan.diff_from_previous = []

        if persist:
            self.persist()

    def recalculate(
        self,
        operation: str,
        prev_plan: Optional[DispatchPlan],
        prev_incidents: Optional[List[Incident]],
        audio_files: Optional[List[Dict]] = None,
        raw_reports: Optional[List[RawCallerReport]] = None,
    ) -> None:
        self.plan_version += 1
        updated_incs, new_plan = lg_engine.run_pipeline(
            operation=operation,
            incidents=self.incidents,
            resources=self.resources,
            weights=self.weights,
            solver_mode=self.solver_mode,
            plan_version=self.plan_version,
            prev_plan=prev_plan,
            prev_incidents=prev_incidents,
            audio_files=audio_files,
            raw_reports=raw_reports,
        )
        self.incidents = updated_incs
        self.current_plan = new_plan

        self.comparison_greedy_plan = solve_greedy(
            self.incidents,
            self.resources,
            router,
            self.weights.normalized(),
            plan_version=self.plan_version,
        )

    def to_response(self) -> Dict:
        return {
            "region": "Visakhapatnam & Vizianagaram Districts (AP, India)",
            "scenario_id": self.scenario_id,
            "scenario_note": self.scenario_note,
            "solver_mode": self.solver_mode,
            "using_osm_graph": router.using_osm_graph,
            "osm_nodes": len(router.node_coords),
            "gazetteer_places": len(gazetteer.places),
            "groq_configured": bool(os.getenv("GROQ_API_KEY", "").strip()),
            "gemini_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
            "postgres_configured": db_store.is_connected,
            "storage_backend": "Supabase PostgreSQL" if db_store.is_connected else "In-Memory",
            "weights": self.weights.model_dump(),
            "normalized_weights": self.weights.normalized(),
            "weight_docs": get_weight_documentation(),
            "incidents": [i.model_dump() for i in self.incidents],
            "resources": [r.model_dump() for r in self.resources],
            "plan": self.current_plan.model_dump() if self.current_plan else None,
            "active_missions": self.active_missions,
            "greedy_comparison": (
                {
                    "coverage_score": self.comparison_greedy_plan.coverage_score,
                    "avg_eta_min": self.comparison_greedy_plan.avg_eta_min,
                    "p1_avg_eta_min": self.comparison_greedy_plan.p1_avg_eta_min,
                    "unmet_count": len(self.comparison_greedy_plan.unmet_incidents),
                    "solve_time_ms": self.comparison_greedy_plan.solve_time_ms,
                }
                if self.comparison_greedy_plan
                else None
            ),
            "audit_log": [a.model_dump() for a in reversed(self.audit_log[-40:])],
        }


state = AppState()

_persist_cond = threading.Condition()
_pending_snapshot: Optional[Dict[str, Any]] = None


def _bg_persist_loop() -> None:
    global _pending_snapshot
    while True:
        with _persist_cond:
            while _pending_snapshot is None:
                _persist_cond.wait()
            snap = _pending_snapshot
            _pending_snapshot = None
        db_store.save_state(**snap)


if db_store.is_connected:
    threading.Thread(target=_bg_persist_loop, daemon=True, name="supabase-sync").start()


def _schedule_bg_persist() -> None:
    global _pending_snapshot
    if not db_store.is_connected:
        return
    snap = state.snapshot_for_persist()
    with _persist_cond:
        _pending_snapshot = snap
        _persist_cond.notify()


async def _push_live_update() -> Dict:
    _schedule_bg_persist()
    payload = state.to_response()
    await ws_manager.broadcast_json({"type": "STATE_UPDATE", "data": payload})
    return payload


class ModeRequest(BaseModel):
    solver_mode: Literal["CPSAT", "GREEDY"]


class LoginRequest(BaseModel):
    email: str
    password: str


class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str
    security_code: str


class RawSignalRequest(BaseModel):
    raw_text: str
    lat: Optional[float] = None
    lon: Optional[float] = None
    device_id: Optional[str] = None
    source_channel: Literal["AUDIO_WHISPER", "LIVE_MIC", "MOBILE_SOS", "TEXT_FORM"] = "MOBILE_SOS"


def _build_sos_tracking_payload(incident_id: str) -> Optional[Dict[str, Any]]:
    inc = next((i for i in state.incidents if i.id == incident_id), None)
    if not inc:
        return None
    active = [m for m in state.active_missions if m.get("incident_id") == incident_id]
    pending = [
        a for a in (state.current_plan.allocations if state.current_plan else [])
        if a.incident_id == incident_id
    ]
    if inc.status == "RESOLVED":
        stage = "RESOLVED"
    elif active or inc.status == "DISPATCHED":
        stage = "DISPATCHED"
    elif pending:
        stage = "AWAITING_COMMANDER"
    else:
        stage = "QUEUED"

    assigned_units = [
        {
            "unit_callsign": m.get("unit_callsign"),
            "unit_type": m.get("unit_type"),
            "station_name": m.get("station_name"),
            "eta_min": m.get("eta_min"),
            "approval_status": m.get("approval_status", "APPROVED"),
        }
        for m in active
    ]
    if not assigned_units:
        assigned_units = [
            {
                "unit_callsign": a.unit_callsign,
                "unit_type": a.unit_type,
                "station_name": a.station_name,
                "eta_min": a.eta_min,
                "approval_status": a.approval_status,
            }
            for a in pending
        ]
    return {
        "incident_id": inc.id,
        "title": inc.title,
        "zone": inc.zone,
        "status": inc.status,
        "vulnerable_reason": inc.vulnerable_reason,
        "stage": stage,
        "assigned_units": assigned_units,
    }


@app.post("/api/auth/login")
def login_commander(req: LoginRequest) -> Dict[str, Any]:
    user = verify_commander_credentials(req.email, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid commander email or password")
    token = create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": 86400,
        "user": user,
    }


@app.post("/api/auth/register")
def register_commander(req: RegisterRequest) -> Dict[str, Any]:
    user, err_msg, code_status = register_commander_account(
        name=req.name,
        email=req.email,
        password=req.password,
        security_code=req.security_code,
    )
    if not user:
        raise HTTPException(status_code=code_status, detail=err_msg or "Registration failed")
    token = create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": 86400,
        "user": user,
    }


@app.get("/api/auth/me")
def get_current_commander(user: Dict[str, Any] = Depends(require_commander)) -> Dict[str, Any]:
    return {
        "email": user.get("sub"),
        "name": user.get("name"),
        "role": user.get("role"),
    }


@app.get("/api/sos/track/{incident_id}")
def track_citizen_sos(incident_id: str) -> Dict[str, Any]:
    payload = _build_sos_tracking_payload(incident_id)
    if not payload:
        raise HTTPException(status_code=404, detail="SOS incident not found")
    return payload


@app.websocket("/ws/live")
async def websocket_endpoint(ws: WebSocket) -> None:
    token = ws.query_params.get("token", "").strip()
    if not decode_access_token(token):
        await ws.close(code=1008)
        return
    await ws_manager.connect(ws)
    try:
        await ws.send_json({"type": "STATE_UPDATE", "data": state.to_response()})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)


@app.get("/api/health")
def health() -> Dict:
    return {
        "status": "ok",
        "app_name": APP_NAME,
        "region": "Visakhapatnam & Vizianagaram, Andhra Pradesh",
        "using_osm_graph": router.using_osm_graph,
        "osm_nodes": len(router.node_coords),
        "gazetteer_places": len(gazetteer.places),
        "groq_configured": bool(os.getenv("GROQ_API_KEY", "").strip()),
        "gemini_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "postgres_configured": db_store.is_connected,
        "storage_backend": "Supabase PostgreSQL" if db_store.is_connected else "In-Memory",
        "db_error": db_store.last_error,
    }


@app.get("/api/places/search")
def search_places(q: str = "", _user: Dict = Depends(require_commander)) -> List[Dict]:
    ql = q.strip().lower()
    if not ql:
        return gazetteer.places[:25]
    return [p for p in gazetteer.places if ql in p["name"].lower()][:25]


@app.get("/api/network/info")
def network_info(_user: Dict = Depends(require_commander)) -> Dict:
    lan_ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        lan_ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    return {"lan_ip": lan_ip}


@app.get("/api/scenarios")
def list_scenarios(_user: Dict = Depends(require_commander)) -> List[Dict]:
    return get_ap_scenario_catalog()


@app.post("/api/scenarios/{scenario_id}/load")
async def load_scenario_endpoint(scenario_id: str, _user: Dict = Depends(require_commander)) -> Dict:
    valid = {s["id"] for s in get_ap_scenario_catalog()}
    if scenario_id not in valid:
        raise HTTPException(status_code=404, detail=f"Unknown scenario: {scenario_id}")
    state.load(scenario_id, commit_baseline=(scenario_id == "vizag_vzm_surge"))
    return await _push_live_update()


@app.get("/api/state")
def get_state(_user: Dict = Depends(require_commander)) -> Dict:
    return state.to_response()


@app.put("/api/weights")
async def update_weights(weights: UrgencyWeights, _user: Dict = Depends(require_commander)) -> Dict:
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]
    state.weights = weights
    state.recalculate(operation="WEIGHTS_UPDATE", prev_plan=prev_plan, prev_incidents=prev_incidents)
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="WEIGHTS_UPDATED",
            dispatcher_name="Human Analyst",
            note=f"Normalized weights: {state.weights.normalized()}",
        )
    )
    return await _push_live_update()


@app.post("/api/plan/mode")
async def switch_solver_mode(req: ModeRequest, _user: Dict = Depends(require_commander)) -> Dict:
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]
    state.solver_mode = req.solver_mode
    state.recalculate(operation="MODE_SWITCH", prev_plan=prev_plan, prev_incidents=prev_incidents)
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="SOLVER_MODE_CHANGED",
            dispatcher_name="Human Analyst",
            note=f"Switched active solver to {req.solver_mode}",
        )
    )
    return await _push_live_update()


@app.post("/api/incidents")
async def add_incident(req: AddIncidentRequest, _user: Dict = Depends(require_commander)) -> Dict:
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]

    addr_clean = (req.address or "").strip()
    raw = RawCallerReport(
        report_id=f"REP-{uuid.uuid4().hex[:6]}",
        caller_text=f"{req.title} at {addr_clean}" if addr_clean else req.title,
        incident_type_hint=req.incident_type,
        location_phrase=addr_clean or None,
        lat=req.lat,
        lon=req.lon,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        people_affected=req.people_affected,
        vulnerable_site=req.vulnerable_site,
        escalation_risk=req.escalation_risk,
        source_channel="TEXT_FORM",
    )
    state.recalculate(
        operation="ADD_INCIDENT",
        prev_plan=prev_plan,
        prev_incidents=prev_incidents,
        raw_reports=[raw],
    )
    if state.incidents and (
        req.wait_minutes > 0
        or req.report_count > 1
        or req.required_units
        or req.required_capacity
        or req.max_response_min
    ):
        newest = max(state.incidents, key=lambda x: x.timestamp_iso)
        newest.wait_minutes = max(newest.wait_minutes, req.wait_minutes)
        newest.report_count = max(newest.report_count, req.report_count)
        if req.required_units:
            newest.required_units = req.required_units
        if req.required_capacity:
            newest.required_capacity = req.required_capacity
        if req.max_response_min:
            newest.max_response_min = req.max_response_min
        state.plan_version -= 1
        state.recalculate(operation="ADD_INCIDENT", prev_plan=prev_plan, prev_incidents=prev_incidents)

    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="INCIDENT_ADDED",
            dispatcher_name="Intake Operator",
            note=f"Injected '{req.title}' ({req.address})",
        )
    )
    return await _push_live_update()


@app.post("/api/reports/fuse")
async def ingest_raw_reports(reports: List[RawCallerReport], _user: Dict = Depends(require_commander)) -> Dict:
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]
    state.recalculate(
        operation="FUSE_REPORTS",
        prev_plan=prev_plan,
        prev_incidents=prev_incidents,
        raw_reports=reports,
    )
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="REPORTS_FUSED",
            dispatcher_name="AI Triage Pipeline",
            note=f"Processed {len(reports)} report(s) via Gemini/BM25 + Gazetteer.",
        )
    )
    return await _push_live_update()


@app.post("/api/intake/signal")
async def ingest_raw_signal(
    req: RawSignalRequest,
    commander: Optional[Dict[str, Any]] = Depends(optional_commander),
) -> Dict:
    """Zero-form emergency signal ingestion (SMS / voice transcript / mobile SOS fallback)."""
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]
    raw = RawCallerReport(
        report_id=f"SIG-{uuid.uuid4().hex[:6]}",
        caller_text=req.raw_text.strip(),
        lat=req.lat,
        lon=req.lon,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        source_channel=req.source_channel,
        device_id=req.device_id,
    )
    state.recalculate(
        operation="RAW_SIGNAL_INTAKE",
        prev_plan=prev_plan,
        prev_incidents=prev_incidents,
        raw_reports=[raw],
    )
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="SIGNAL_INGESTED",
            dispatcher_name="Mobile SOS / Signal",
            note=f"Zero-form ingestion: '{req.raw_text[:80]}'",
        )
    )
    payload = await _push_live_update()
    matched = next(
        (i for i in state.incidents if any(fr.report_id == raw.report_id for fr in i.fused_reports)),
        None,
    )
    receipt = {
        "report_id": raw.report_id,
        "transcript": raw.caller_text,
        "incident_id": matched.id if matched else None,
        "incident_title": matched.title if matched else None,
        "vulnerable_reason": matched.vulnerable_reason if matched else None,
    }
    tracking = _build_sos_tracking_payload(matched.id) if matched else None
    if commander:
        payload["intake_receipt"] = receipt
        if tracking:
            payload["tracking"] = tracking
        return payload
    return {
        "status": "received",
        "app_name": APP_NAME,
        "intake_receipt": receipt,
        "tracking": tracking,
    }


@app.post("/api/intake/audio")
async def ingest_audio_recordings(
    files: List[UploadFile] = File(...),
    caller_lat: Optional[float] = Form(None),
    caller_lon: Optional[float] = Form(None),
    device_id: Optional[str] = Form(None),
    source_channel: Literal["AUDIO_WHISPER", "LIVE_MIC", "MOBILE_SOS"] = Form("AUDIO_WHISPER"),
    commander: Optional[Dict[str, Any]] = Depends(optional_commander),
) -> Dict:
    """Drop voice clips or Mobile SOS audio -> Groq Whisper -> Gemini+BM25 Fusion -> CP-SAT -> WebSocket."""
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]

    audio_payloads: List[Dict] = []
    now_iso = datetime.now(timezone.utc).isoformat()
    report_ids: List[str] = []
    for idx, f in enumerate(files):
        raw_bytes = await f.read()
        safe_name = f"{uuid.uuid4().hex[:8]}_{Path(f.filename or f'call_{idx}.wav').name}"
        save_path = AUDIO_UPLOAD_DIR / safe_name
        save_path.write_bytes(raw_bytes)
        rid = f"AUD-{uuid.uuid4().hex[:6]}"
        report_ids.append(rid)
        audio_payloads.append(
            {
                "report_id": rid,
                "filename": f.filename or safe_name,
                "bytes_data": raw_bytes,
                "audio_url": f"/api/audio/{safe_name}",
                "lat": caller_lat,
                "lon": caller_lon,
                "device_id": device_id,
                "timestamp_iso": now_iso,
                "source_channel": source_channel,
            }
        )

    state.recalculate(
        operation="AUDIO_INTAKE",
        prev_plan=prev_plan,
        prev_incidents=prev_incidents,
        audio_files=audio_payloads,
    )
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="MOBILE_SOS_VOICE" if source_channel == "MOBILE_SOS" else "AUDIO_CALLS_PROCESSED",
            dispatcher_name="Mobile SOS" if source_channel == "MOBILE_SOS" else "Voice Intake",
            note=f"Ingested {len(files)} voice recording(s) via {source_channel}.",
        )
    )
    payload = await _push_live_update()

    matched_inc = None
    matched_rep = None
    for inc in state.incidents:
        for fr in inc.fused_reports:
            if fr.report_id in report_ids:
                matched_inc = inc
                matched_rep = fr
    receipt = {
        "report_id": report_ids[-1] if report_ids else None,
        "transcript": matched_rep.caller_text if matched_rep else "",
        "incident_id": matched_inc.id if matched_inc else None,
        "incident_title": matched_inc.title if matched_inc else None,
        "vulnerable_reason": matched_inc.vulnerable_reason if matched_inc else None,
    }
    tracking = _build_sos_tracking_payload(matched_inc.id) if matched_inc else None
    if commander:
        payload["intake_receipt"] = receipt
        if tracking:
            payload["tracking"] = tracking
        return payload
    return {
        "status": "received",
        "app_name": APP_NAME,
        "intake_receipt": receipt,
        "tracking": tracking,
    }


@app.get("/api/audio/{filename}")
def get_uploaded_audio(
    filename: str,
    _user: Dict = Depends(require_commander_or_query),
) -> FileResponse:
    safe = Path(filename).name
    fpath = AUDIO_UPLOAD_DIR / safe
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="Audio clip not found")
    return FileResponse(fpath)


@app.post("/api/intake/upload")
async def upload_dataset(
    file: UploadFile = File(...),
    _user: Dict = Depends(require_commander),
) -> Dict:
    """Upload custom CSV or JSON incidents/resources dataset (Req 01)."""
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]
    raw_bytes = await file.read()
    incs, res_list = parse_uploaded_csv_or_json(file.filename or "data.csv", raw_bytes)
    if incs:
        state.incidents = incs
    if res_list:
        state.resources = res_list
    state.recalculate(operation="DATASET_UPLOAD", prev_plan=prev_plan, prev_incidents=prev_incidents)
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="DATASET_UPLOADED",
            dispatcher_name="Operator",
            note=f"Loaded {len(incs)} incident(s) and {len(res_list)} resource(s) from {file.filename}.",
        )
    )
    return await _push_live_update()


@app.post("/api/incidents/{incident_id}/split/{report_id}")
async def split_fused_report(
    incident_id: str,
    report_id: str,
    _user: Dict = Depends(require_commander),
) -> Dict:
    """Human safety control: split an accidentally merged call recording into its own separate incident."""
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]
    target = next((i for i in state.incidents if i.id == incident_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Incident not found")
    if len(target.fused_reports) <= 1:
        raise HTTPException(status_code=400, detail="Incident has only 1 report; cannot split")

    rep = next((r for r in target.fused_reports if r.report_id == report_id), None)
    if not rep:
        raise HTTPException(status_code=404, detail="Report ID not found in incident")

    target.fused_reports = [r for r in target.fused_reports if r.report_id != report_id]
    target.fused_texts = [r.caller_text for r in target.fused_reports]
    target.report_count = len(target.fused_reports)

    raw_split = RawCallerReport(
        report_id=rep.report_id,
        caller_text=rep.caller_text,
        location_phrase=rep.extracted_location,
        timestamp_iso=rep.timestamp_iso,
        audio_filename=rep.audio_filename,
        audio_url=rep.audio_url,
        source_channel="TEXT_FORM",
    )
    state.recalculate(
        operation="SPLIT_REPORT",
        prev_plan=prev_plan,
        prev_incidents=prev_incidents,
        raw_reports=[raw_split],
    )
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="HUMAN_SPLIT_CALL",
            incident_id=incident_id,
            dispatcher_name="Dispatcher",
            note=f"Split report {report_id} out of {incident_id} into separate incident.",
        )
    )
    return await _push_live_update()


@app.patch("/api/incidents/{incident_id}/resolve")
async def resolve_incident(
    incident_id: str,
    _user: Dict = Depends(require_commander),
) -> Dict:
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]
    target = next((i for i in state.incidents if i.id == incident_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Incident not found")
    target.status = "RESOLVED"

    # Release any human-approved DISPATCHED units assigned to this incident back to AVAILABLE
    released_unit_ids = {
        m["unit_id"] for m in state.active_missions if m["incident_id"] == incident_id
    }
    for u in state.resources:
        if u.id in released_unit_ids and u.status == "DISPATCHED":
            u.status = "AVAILABLE"
            u.unavailable_reason = None
    state.active_missions = [
        m for m in state.active_missions if m["incident_id"] != incident_id
    ]

    state.recalculate(operation="RESOLVE_INCIDENT", prev_plan=prev_plan, prev_incidents=prev_incidents)
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="INCIDENT_RESOLVED",
            incident_id=incident_id,
            dispatcher_name="Dispatcher",
            note=f"Marked '{target.title}' resolved; released {len(released_unit_ids)} unit(s).",
        )
    )
    return await _push_live_update()


@app.patch("/api/resources/{unit_id}")
async def toggle_resource(
    unit_id: str,
    req: ToggleResourceRequest,
    _user: Dict = Depends(require_commander),
) -> Dict:
    prev_plan = state.current_plan
    prev_incidents = [i.model_copy(deep=True) for i in state.incidents]
    unit = next((u for u in state.resources if u.id == unit_id), None)
    if not unit:
        raise HTTPException(status_code=404, detail="Resource unit not found")
    unit.status = req.status
    unit.unavailable_reason = req.reason if req.status != "AVAILABLE" else None

    # If a dispatched unit goes offline, reopen its incident so CP-SAT recommends a replacement
    if req.status != "AVAILABLE":
        affected_inc_ids = {
            m["incident_id"] for m in state.active_missions if m["unit_id"] == unit_id
        }
        if affected_inc_ids:
            for m in state.active_missions:
                if m["incident_id"] in affected_inc_ids and m["unit_id"] != unit_id:
                    other_u = next((ru for ru in state.resources if ru.id == m["unit_id"]), None)
                    if other_u and other_u.status == "DISPATCHED":
                        other_u.status = "AVAILABLE"
                        other_u.unavailable_reason = None
            state.active_missions = [
                m for m in state.active_missions if m["incident_id"] not in affected_inc_ids
            ]
            for inc in state.incidents:
                if inc.id in affected_inc_ids and inc.status == "DISPATCHED":
                    inc.status = "OPEN"

    state.recalculate(operation="RESOURCE_TOGGLE", prev_plan=prev_plan, prev_incidents=prev_incidents)
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action="RESOURCE_STATUS_CHANGED",
            unit_id=unit_id,
            dispatcher_name="Fleet Control",
            note=f"{unit.callsign} -> {req.status}" + (f" ({req.reason})" if req.reason else ""),
        )
    )
    return await _push_live_update()


@app.post("/api/incidents/{incident_id}/decision")
async def human_decision_for_incident(
    incident_id: str,
    req: HumanDecisionRequest,
    _user: Dict = Depends(require_commander),
) -> Dict:
    """Approve or Hold ALL pending allocated units for a single incident in one click."""
    if not state.current_plan:
        raise HTTPException(status_code=400, detail="No active plan")
    matching = [a for a in state.current_plan.allocations if a.incident_id == incident_id]
    if not matching:
        raise HTTPException(status_code=404, detail="No allocations found for incident")

    dispatcher = (req.dispatcher_name or "").strip() or "Commander-01"
    unit_names: List[str] = []
    for alloc in matching:
        if req.decision == "APPROVE":
            if alloc.approval_status in ("APPROVED", "OVERRIDDEN"):
                unit_names.append(alloc.unit_callsign)
                continue
            alloc.approval_status = "APPROVED"
        elif req.decision == "HOLD":
            if alloc.approval_status in ("APPROVED", "OVERRIDDEN"):
                continue
            alloc.approval_status = "HELD"
        else:
            raise HTTPException(status_code=400, detail="Use allocation endpoint for unit-level OVERRIDE")

        alloc.approved_by = dispatcher
        alloc.human_note = req.note
        unit_names.append(alloc.unit_callsign)

        if req.decision == "APPROVE":
            dispatched_unit = next((u for u in state.resources if u.id == alloc.unit_id), None)
            if dispatched_unit:
                dispatched_unit.status = "DISPATCHED"
                dispatched_unit.unavailable_reason = f"Dispatched to {alloc.incident_title}"
            mission_dict = alloc.model_dump()
            mission_dict["dispatched_at"] = datetime.now(timezone.utc).isoformat()
            state.active_missions = [
                m for m in state.active_missions if m["allocation_id"] != alloc.allocation_id
            ]
            state.active_missions.append(mission_dict)

    if req.decision == "APPROVE":
        inc_obj = next((i for i in state.incidents if i.id == incident_id), None)
        if inc_obj:
            inc_obj.status = "DISPATCHED"

    lg_engine.resume_after_human_decision(state.plan_version)
    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action=f"HUMAN_BATCH_{req.decision}",
            incident_id=incident_id,
            dispatcher_name=dispatcher,
            note=f"{req.decision} all {len(unit_names)} unit(s) [{', '.join(unit_names)}] at once.",
        )
    )
    return await _push_live_update()


@app.post("/api/allocations/{allocation_id}/decision")
async def human_decision(
    allocation_id: str,
    req: HumanDecisionRequest,
    _user: Dict = Depends(require_commander),
) -> Dict:
    if not state.current_plan:
        raise HTTPException(status_code=400, detail="No active plan")
    alloc = next((a for a in state.current_plan.allocations if a.allocation_id == allocation_id), None)
    if not alloc:
        raise HTTPException(status_code=404, detail="Allocation not found")

    prev_unit_id = alloc.unit_id
    if req.decision == "APPROVE":
        alloc.approval_status = "APPROVED"
    elif req.decision == "HOLD":
        alloc.approval_status = "HELD"
    elif req.decision == "OVERRIDE":
        if not req.override_unit_id:
            raise HTTPException(status_code=400, detail="override_unit_id required for OVERRIDE")
        new_unit = next((u for u in state.resources if u.id == req.override_unit_id), None)
        if not new_unit or new_unit.status != "AVAILABLE":
            raise HTTPException(status_code=400, detail="Override unit must exist and be AVAILABLE")
        inc = next((i for i in state.incidents if i.id == alloc.incident_id), None)
        if inc:
            d_km, eta_m, coords = router.route(new_unit.lat, new_unit.lon, inc.lat, inc.lon)
            if d_km > new_unit.max_travel_km:
                raise HTTPException(
                    status_code=400,
                    detail=f"Override blocked: {new_unit.callsign} distance {d_km:.1f} km exceeds max range {new_unit.max_travel_km} km",
                )
            alloc.distance_km = d_km
            alloc.eta_min = eta_m
            alloc.route_coords = coords
        alloc.unit_id = new_unit.id
        alloc.unit_callsign = new_unit.callsign
        alloc.unit_type = new_unit.unit_type
        alloc.station_name = new_unit.station_name
        alloc.approval_status = "OVERRIDDEN"
        alloc.reasons.insert(
            0,
            f"HUMAN OVERRIDE by {req.dispatcher_name}: switched from {prev_unit_id} to {new_unit.callsign}.",
        )

    alloc.approved_by = req.dispatcher_name
    alloc.human_note = req.note
    lg_engine.resume_after_human_decision(state.plan_version)

    # Once approved/overridden, commit unit as DISPATCHED and lock active mission
    if req.decision in ("APPROVE", "OVERRIDE"):
        dispatched_unit = next((u for u in state.resources if u.id == alloc.unit_id), None)
        if dispatched_unit:
            dispatched_unit.status = "DISPATCHED"
            dispatched_unit.unavailable_reason = f"Dispatched to {alloc.incident_title}"
        mission_dict = alloc.model_dump()
        mission_dict["dispatched_at"] = datetime.now(timezone.utc).isoformat()
        state.active_missions = [
            m for m in state.active_missions if m["allocation_id"] != alloc.allocation_id
        ]
        state.active_missions.append(mission_dict)

        inc_allocs = [a for a in state.current_plan.allocations if a.incident_id == alloc.incident_id]
        if inc_allocs and all(a.approval_status in ("APPROVED", "OVERRIDDEN") for a in inc_allocs):
            inc_obj = next((i for i in state.incidents if i.id == alloc.incident_id), None)
            if inc_obj:
                inc_obj.status = "DISPATCHED"

    state.audit_log.append(
        AuditLogEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            plan_version=state.plan_version,
            action=f"HUMAN_{req.decision}",
            incident_id=alloc.incident_id,
            unit_id=alloc.unit_id,
            previous_unit_id=prev_unit_id if req.decision == "OVERRIDE" else None,
            dispatcher_name=req.dispatcher_name,
            note=req.note or f"Dispatcher executed {req.decision} on {alloc.unit_callsign}",
        )
    )
    return await _push_live_update()


# --- Single-server production SPA serving (serves frontend/dist directly alongside API & WebSockets) ---
FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if (FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")


@app.get("/manifest.webmanifest")
def serve_pwa_manifest() -> FileResponse:
    manifest_file = FRONTEND_DIST / "manifest.webmanifest"
    if manifest_file.exists():
        return FileResponse(manifest_file, media_type="application/manifest+json")
    public_manifest = FRONTEND_DIST.parent / "public" / "manifest.webmanifest"
    if public_manifest.exists():
        return FileResponse(public_manifest, media_type="application/manifest+json")
    raise HTTPException(status_code=404, detail="Manifest not built")


@app.get("/icon-108.svg")
def serve_pwa_icon() -> FileResponse:
    icon_file = FRONTEND_DIST / "icon-108.svg"
    if icon_file.exists():
        return FileResponse(icon_file, media_type="image/svg+xml")
    public_icon = FRONTEND_DIST.parent / "public" / "icon-108.svg"
    if public_icon.exists():
        return FileResponse(public_icon, media_type="image/svg+xml")
    raise HTTPException(status_code=404, detail="Icon not found")


@app.get("/{full_path:path}")
def serve_spa_frontend(full_path: str) -> FileResponse:
    if full_path.startswith("api/") or full_path.startswith("ws/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")
    index_html = FRONTEND_DIST / "index.html"
    if index_html.exists():
        return FileResponse(index_html)
    raise HTTPException(
        status_code=404,
        detail="Frontend production bundle not built yet. Run 'npm run build' in frontend/.",
    )
