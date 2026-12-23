from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from ortools.sat.python import cp_model

from .ap_geocoder import AP_COVERAGE_ZONES, haversine_km
from .models import (
    AllocationRecommendation,
    DispatchPlan,
    Incident,
    ResourceUnit,
    StandbyRelocation,
    UnmetIncident,
    ZoneCoverageStatus,
)
from .plan_diff import compute_plan_diff
from .routing import APRoadRouter


COVERAGE_TARGET_MIN = 11.5


def solve_cpsat(
    incidents: List[Incident],
    units: List[ResourceUnit],
    router: APRoadRouter,
    weights_used: Dict[str, float],
    plan_version: int = 1,
    prev_plan: Optional[DispatchPlan] = None,
    prev_incidents: Optional[List[Incident]] = None,
    max_solve_sec: float = 0.20,
) -> DispatchPlan:
    """
    Exact Coverage-Aware Multi-Incident Dispatch & Standby Relocation via OR-Tools CP-SAT
    for Visakhapatnam & Vizianagaram Districts.
    """
    t0 = time.perf_counter()

    open_incidents = [inc for inc in incidents if inc.status == "OPEN"]
    open_incidents.sort(key=lambda x: (-x.urgency_score, x.id))
    avail_units = [u for u in units if u.status == "AVAILABLE"]
    unavailable_units = [u for u in units if u.status != "AVAILABLE"]

    model = cp_model.CpModel()

    inc_routes: Dict[Tuple[str, str], Tuple[float, float, List[List[float]]]] = {}
    x: Dict[Tuple[str, str], cp_model.IntVar] = {}

    for u in avail_units:
        for inc in open_incidents:
            if inc.required_units.get(u.unit_type, 0) <= 0:
                continue
            # Road distance is always >= straight-line Haversine distance
            if haversine_km(u.lat, u.lon, inc.lat, inc.lon) > u.max_travel_km:
                continue
            d_km, eta_m, coords = router.route(u.lat, u.lon, inc.lat, inc.lon)
            if d_km <= u.max_travel_km:
                inc_routes[(u.id, inc.id)] = (d_km, eta_m, coords)
                x[(u.id, inc.id)] = model.NewBoolVar(f"x_{u.id}_{inc.id}")

    # Precompute zone travel ETAs once (skip A* when Haversine > u.max_travel_km)
    zone_eta_cache: Dict[Tuple[str, int], Tuple[float, float, List[List[float]]]] = {}
    zone_routes: Dict[Tuple[str, int], Tuple[float, float, List[List[float]]]] = {}
    r: Dict[Tuple[str, int], cp_model.IntVar] = {}
    for u in avail_units:
        if u.unit_type not in ("108-ALS", "AP-Engine"):
            continue
        for z_idx, z in enumerate(AP_COVERAGE_ZONES):
            if haversine_km(u.lat, u.lon, z["lat"], z["lon"]) > u.max_travel_km:
                continue
            d_km, eta_m, coords = router.route(u.lat, u.lon, z["lat"], z["lon"])
            zone_eta_cache[(u.id, z_idx)] = (d_km, eta_m, coords)
            if eta_m > COVERAGE_TARGET_MIN and d_km <= u.max_travel_km:
                zone_routes[(u.id, z_idx)] = (d_km, eta_m, coords)
                r[(u.id, z_idx)] = model.NewBoolVar(f"r_{u.id}_{z_idx}")

    for u in avail_units:
        inc_vars = [x[(u.id, inc.id)] for inc in open_incidents if (u.id, inc.id) in x]
        rel_vars = [r[(u.id, z_idx)] for z_idx in range(len(AP_COVERAGE_ZONES)) if (u.id, z_idx) in r]
        if inc_vars or rel_vars:
            model.Add(sum(inc_vars) + sum(rel_vars) <= 1)

    unmet_vars: Dict[Tuple[str, str], cp_model.IntVar] = {}
    cap_shortfall_vars: Dict[str, cp_model.IntVar] = {}
    objective_terms: List[cp_model.LinearExpr] = []

    for inc in open_incidents:
        urg_weight = max(10, int(round(inc.urgency_score * 10)))

        for utype, req_cnt in inc.required_units.items():
            if req_cnt <= 0:
                continue
            matching_vars = [
                x[(u.id, inc.id)]
                for u in avail_units
                if u.unit_type == utype and (u.id, inc.id) in x
            ]
            unmet = model.NewIntVar(0, req_cnt, f"unmet_{inc.id}_{utype}")
            unmet_vars[(inc.id, utype)] = unmet
            model.Add(sum(matching_vars) + unmet == req_cnt)
            objective_terms.append(unmet * (urg_weight * 600))

        assigned_cap = sum(
            u.capacity * x[(u.id, inc.id)]
            for u in avail_units
            if (u.id, inc.id) in x
        )
        cap_short = model.NewIntVar(0, inc.required_capacity, f"cap_short_{inc.id}")
        cap_shortfall_vars[inc.id] = cap_short
        model.Add(assigned_cap + cap_short >= inc.required_capacity)
        objective_terms.append(cap_short * (urg_weight * 50))

        for u in avail_units:
            if (u.id, inc.id) not in x:
                continue
            _, eta_m, _ = inc_routes[(u.id, inc.id)]
            eta_cost = int(round(eta_m * max(1.0, inc.urgency_score / 12.0) * 10))
            if eta_m > inc.max_response_min:
                eta_cost += int(round((eta_m - inc.max_response_min) * urg_weight * 0.4))
            objective_terms.append(x[(u.id, inc.id)] * eta_cost)

    # MEXCLP coverage preservation across all 10 AP zones
    for z_idx, z in enumerate(AP_COVERAGE_ZONES):
        cov_var = model.NewBoolVar(f"cov_z_{z_idx}")
        covering_exprs: List[cp_model.LinearExpr] = []
        for u in avail_units:
            if u.unit_type not in ("108-ALS", "AP-Engine"):
                continue
            cached_z = zone_eta_cache.get((u.id, z_idx))
            if cached_z is None:
                continue
            _, eta_to_z, _ = cached_z
            busy_vars = [x[(u.id, inc.id)] for inc in open_incidents if (u.id, inc.id) in x]
            busy_vars += [r[(u.id, oz)] for oz in range(len(AP_COVERAGE_ZONES)) if (u.id, oz) in r]

            if eta_to_z <= COVERAGE_TARGET_MIN:
                idle_here = model.NewBoolVar(f"idle_{u.id}_z_{z_idx}")
                if busy_vars:
                    model.Add(idle_here + sum(busy_vars) == 1)
                else:
                    model.Add(idle_here == 1)
                covering_exprs.append(idle_here)
            elif (u.id, z_idx) in r:
                covering_exprs.append(r[(u.id, z_idx)])

        if covering_exprs:
            model.Add(sum(covering_exprs) >= cov_var)
        else:
            model.Add(cov_var == 0)

        cov_bonus = int(round(z["demand_weight"] * 420))
        objective_terms.append((1 - cov_var) * cov_bonus)

    for (uid, z_idx), rel_var in r.items():
        _, eta_m, _ = zone_routes[(uid, z_idx)]
        objective_terms.append(rel_var * int(round(130 + eta_m * 8)))

    model.Minimize(sum(objective_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max_solve_sec
    solver.parameters.num_search_workers = 1
    status = solver.Solve(model)

    allocations: List[AllocationRecommendation] = []
    relocations: List[StandbyRelocation] = []
    unmet_incidents: List[UnmetIncident] = []

    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for inc in open_incidents:
            for u in avail_units:
                if (u.id, inc.id) in x and solver.Value(x[(u.id, inc.id)]) == 1:
                    d_km, eta_m, coords = inc_routes[(u.id, inc.id)]

                    alternatives: List[str] = []
                    skipped_closer_available = []
                    for other in units:
                        if other.id == u.id or other.unit_type != u.unit_type:
                            continue
                        if haversine_km(other.lat, other.lon, inc.lat, inc.lon) * 60.0 / 75.0 >= eta_m:
                            continue
                        od_km, oeta_m, _ = router.route(other.lat, other.lon, inc.lat, inc.lon)
                        if oeta_m < eta_m - 0.15:
                            if other.status == "DISPATCHED":
                                alternatives.append(
                                    f"{other.callsign} ({oeta_m:.0f} min away) is already committed to an active emergency."
                                )
                            elif other.status != "AVAILABLE":
                                reason_txt = other.unavailable_reason or "temporarily offline"
                                alternatives.append(
                                    f"{other.callsign} ({oeta_m:.0f} min away) is unavailable ({reason_txt})."
                                )
                            elif od_km > other.max_travel_km:
                                alternatives.append(
                                    f"{other.callsign} exceeds its safe dispatch range for this corridor."
                                )
                            else:
                                assigned_elsewhere = [
                                    oi.title
                                    for oi in open_incidents
                                    if oi.id != inc.id and (other.id, oi.id) in x and solver.Value(x[(other.id, oi.id)]) == 1
                                ]
                                if assigned_elsewhere:
                                    alternatives.append(
                                        f"{other.callsign} ({oeta_m:.0f} min away) was prioritized for '{assigned_elsewhere[0]}'."
                                    )
                                else:
                                    skipped_closer_available.append((other.callsign, oeta_m, other.zone))
                                    alternatives.append(
                                        f"{other.callsign} ({oeta_m:.0f} min away) was held in reserve to protect {other.zone}."
                                    )

                    top_driver = max(inc.factor_breakdown.items(), key=lambda kv: kv[1])[0] if inc.factor_breakdown else "severity"
                    driver_text = {
                        "severity": "critical life or hazard severity reported at the scene",
                        "life_safety": f"{inc.people_affected} person(s) exposed at a sensitive/public site",
                        "wait_time": "extended elapsed wait time requiring immediate attention",
                        "escalation": "high risk of the situation escalating if response is delayed",
                        "corroboration": f"multiple independent caller reports ({inc.report_count} confirmed)",
                    }.get(top_driver, "urgent clinical and safety priority")

                    reasons = [
                        f"Prioritized due to {driver_text}.",
                        f"{u.callsign} ({u.unit_type}) is stationed at {u.station_name} with sufficient crew capacity ({u.capacity}) and an estimated {eta_m:.0f}-minute road arrival ({d_km:.1f} km).",
                    ]
                    if eta_m <= inc.max_response_min:
                        reasons.append(
                            f"Arrives within the recommended {inc.max_response_min:.0f}-minute response window while keeping neighboring districts covered."
                        )
                    else:
                        reasons.append(
                            f"Fastest feasible unit across the road network without stripping nearby high-demand corridors."
                        )

                    if skipped_closer_available:
                        cs, ceta, czone = skipped_closer_available[0]
                        cov_note = (
                            f"The system insists on dispatching {u.callsign} (~{eta_m:.0f} min) rather than closer {cs} (~{ceta:.0f} min) "
                            f"so {czone} keeps an immediate standby reserve for incoming emergencies."
                        )
                    else:
                        cov_note = (
                            f"The system recommends {u.callsign} (~{eta_m:.0f} min from {u.station_name}) as the quickest available {u.unit_type} "
                            f"while preserving standby readiness across Visakhapatnam and Vizianagaram."
                        )

                    if unavailable_units:
                        busy_cnt = sum(1 for uu in unavailable_units if uu.status == "DISPATCHED")
                        off_cnt = len(unavailable_units) - busy_cnt
                        if busy_cnt and off_cnt:
                            reasons.append(f"Selected from the remaining standby pool ({busy_cnt} unit(s) already en route, {off_cnt} offline).")
                        elif busy_cnt:
                            reasons.append(f"Selected from the remaining standby pool while {busy_cnt} unit(s) remain committed to active dispatches.")
                        else:
                            reasons.append(f"Excluded {off_cnt} offline unit(s) from consideration.")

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
                            reasons=reasons,
                            alternatives_considered=alternatives[:4],
                            coverage_impact_note=cov_note,
                        )
                    )

            missing_map: Dict[str, int] = {}
            for utype in inc.required_units:
                if (inc.id, utype) in unmet_vars:
                    val = solver.Value(unmet_vars[(inc.id, utype)])
                    if val > 0:
                        missing_map[utype] = val
            cap_short_val = solver.Value(cap_shortfall_vars[inc.id]) if inc.id in cap_shortfall_vars else 0
            if missing_map or cap_short_val > 0:
                if not missing_map and cap_short_val > 0:
                    missing_map["CAPACITY_SHORTFALL"] = cap_short_val
                unmet_incidents.append(
                    UnmetIncident(
                        incident_id=inc.id,
                        incident_title=inc.title,
                        missing_units=missing_map,
                        reason="Insufficient available units within max travel-distance / capacity constraints.",
                    )
                )

        for (uid, z_idx), rel_var in r.items():
            if solver.Value(rel_var) == 1:
                u = next(unit for unit in avail_units if unit.id == uid)
                z = AP_COVERAGE_ZONES[z_idx]
                d_km, eta_m, coords = zone_routes[(uid, z_idx)]
                relocations.append(
                    StandbyRelocation(
                        unit_id=u.id,
                        unit_callsign=u.callsign,
                        unit_type=u.unit_type,
                        from_station=u.station_name,
                        to_station=f"{z['zone']} Staging",
                        to_zone=z["zone"],
                        distance_km=d_km,
                        eta_min=eta_m,
                        route_coords=coords,
                        reason=(
                            f"Relocating idle {u.callsign} from {u.zone} to cover {z['zone']} "
                            f"(demand weight {z['demand_weight']}) after surge dispatches."
                        ),
                    )
                )

    zone_cov: List[ZoneCoverageStatus] = []
    covered_weight = 0.0
    total_weight = sum(z["demand_weight"] for z in AP_COVERAGE_ZONES)

    relocated_to_zone = {rel.to_zone: rel for rel in relocations}
    dispatched_ids = {a.unit_id for a in allocations}
    relocated_ids = {rel.unit_id for rel in relocations}

    for z_idx, z in enumerate(AP_COVERAGE_ZONES):
        cnt = 0
        for u in avail_units:
            if u.unit_type not in ("108-ALS", "AP-Engine"):
                continue
            if u.id in dispatched_ids:
                continue
            if u.id in relocated_ids:
                if relocated_to_zone.get(z["zone"]) and relocated_to_zone[z["zone"]].unit_id == u.id:
                    cnt += 1
                continue
            cached_z = zone_eta_cache.get((u.id, z_idx))
            if cached_z is not None and cached_z[1] <= COVERAGE_TARGET_MIN:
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
        solver_mode="CPSAT",
        solve_time_ms=solve_ms,
        weights_used=weights_used,
        allocations=allocations,
        relocations=relocations,
        unmet_incidents=unmet_incidents,
        zone_coverage=zone_cov,
        coverage_score=round((covered_weight / total_weight) * 100.0, 1) if total_weight else 100.0,
        avg_eta_min=round(sum(etas) / len(etas), 2) if etas else 0.0,
        p1_avg_eta_min=round(sum(p1_etas) / len(p1_etas), 2) if p1_etas else 0.0,
    )
    plan.diff_from_previous = compute_plan_diff(prev_plan, plan, prev_incidents, incidents)
    return plan
