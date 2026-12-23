from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

from .ap_geocoder import AP_COVERAGE_ZONES
from .models import (
    AllocationRecommendation,
    DispatchPlan,
    Incident,
    ResourceUnit,
    UnmetIncident,
    ZoneCoverageStatus,
)
from .plan_diff import compute_plan_diff
from .routing import APRoadRouter


COVERAGE_TARGET_MIN = 11.5


def solve_greedy(
    incidents: List[Incident],
    units: List[ResourceUnit],
    router: APRoadRouter,
    weights_used: Dict[str, float],
    plan_version: int = 1,
    prev_plan: Optional[DispatchPlan] = None,
    prev_incidents: Optional[List[Incident]] = None,
) -> DispatchPlan:
    """Baseline legacy 108/101 dispatcher: arrival-ordered nearest available unit without global coverage protection."""
    t0 = time.perf_counter()

    open_incidents = [inc for inc in incidents if inc.status == "OPEN"]
    ordered = sorted(open_incidents, key=lambda x: (-x.wait_minutes, -x.urgency_score, x.id))
    available_ids = {u.id for u in units if u.status == "AVAILABLE"}
    unit_map = {u.id: u for u in units}

    allocations: List[AllocationRecommendation] = []
    unmet_incidents: List[UnmetIncident] = []

    for inc in ordered:
        missing: Dict[str, int] = {}
        assigned_cap = 0
        for utype, req_cnt in inc.required_units.items():
            candidates = []
            for uid in available_ids:
                u = unit_map[uid]
                if u.unit_type != utype:
                    continue
                d_km, eta_m, coords = router.route(u.lat, u.lon, inc.lat, inc.lon)
                if d_km <= u.max_travel_km:
                    candidates.append((eta_m, d_km, coords, u))
            candidates.sort(key=lambda x: (x[0], x[1], x[3].id))

            taken = 0
            for eta_m, d_km, coords, u in candidates[:req_cnt]:
                available_ids.remove(u.id)
                taken += 1
                assigned_cap += u.capacity
                allocations.append(
                    AllocationRecommendation(
                        allocation_id=f"ALLOC-{inc.id}-{u.id}",
                        incident_id=inc.id,
                        incident_title=inc.title,
                        unit_id=u.id,
                        unit_callsign=u.callsign,
                        unit_type=u.unit_type,
                        station_name=u.station_name,
                        distance_km=d_km,
                        eta_min=eta_m,
                        route_coords=coords,
                        urgency_score=inc.urgency_score,
                        urgency_rank=inc.urgency_rank,
                        reasons=[
                            f"Greedy nearest available {u.unit_type} ({eta_m:.1f} min, {d_km:.2f} km).",
                            "No global inter-district coverage preservation or standby rebalancing applied.",
                        ],
                        alternatives_considered=[],
                        coverage_impact_note="Legacy nearest-unit rule ignores downstream zone coverage.",
                    )
                )
            if taken < req_cnt:
                missing[utype] = req_cnt - taken

        if missing or assigned_cap < inc.required_capacity:
            unmet_incidents.append(
                UnmetIncident(
                    incident_id=inc.id,
                    incident_title=inc.title,
                    missing_units=missing if missing else {"CAPACITY_GAP": max(1, inc.required_capacity - assigned_cap)},
                    reason="No available units of required type within max travel-distance constraint.",
                )
            )

    zone_cov: List[ZoneCoverageStatus] = []
    covered_weight = 0.0
    total_weight = sum(z["demand_weight"] for z in AP_COVERAGE_ZONES)

    for z in AP_COVERAGE_ZONES:
        cnt = 0
        for uid in available_ids:
            u = unit_map[uid]
            if u.unit_type in ("108-ALS", "AP-Engine"):
                _, eta_m, _ = router.route(u.lat, u.lon, z["lat"], z["lon"])
                if eta_m <= COVERAGE_TARGET_MIN:
                    cnt += 1
        is_cov = cnt > 0
        if is_cov:
            covered_weight += z["demand_weight"]
        zone_cov.append(
            ZoneCoverageStatus(
                zone=z["zone"],
                district=z["district"],
                demand_weight=z["demand_weight"],
                center_lat=z["lat"],
                center_lon=z["lon"],
                covering_units_within_target=cnt,
                is_covered=is_cov,
            )
        )

    etas = [a.eta_min for a in allocations]
    p1_etas = [
        a.eta_min
        for a in allocations
        if next((i.base_severity for i in open_incidents if i.id == a.incident_id), 0.0) >= 0.85
    ]

    solve_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    plan = DispatchPlan(
        plan_version=plan_version,
        generated_at=datetime.now(timezone.utc).isoformat(),
        solver_mode="GREEDY",
        solve_time_ms=solve_ms,
        weights_used=weights_used,
        allocations=allocations,
        relocations=[],
        unmet_incidents=unmet_incidents,
        zone_coverage=zone_cov,
        coverage_score=round((covered_weight / total_weight) * 100.0, 1) if total_weight else 100.0,
        avg_eta_min=round(sum(etas) / len(etas), 2) if etas else 0.0,
        p1_avg_eta_min=round(sum(p1_etas) / len(p1_etas), 2) if p1_etas else 0.0,
    )
    plan.diff_from_previous = compute_plan_diff(prev_plan, plan, prev_incidents, incidents)
    return plan
