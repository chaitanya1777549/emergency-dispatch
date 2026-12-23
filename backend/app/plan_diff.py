from __future__ import annotations

from typing import Dict, List, Optional, Tuple
from .models import DispatchPlan, Incident, PlanChangeItem


def compute_plan_diff(
    prev_plan: Optional[DispatchPlan],
    new_plan: DispatchPlan,
    prev_incidents: Optional[List[Incident]] = None,
    new_incidents: Optional[List[Incident]] = None,
) -> List[PlanChangeItem]:
    """Compare previous vs. revised dispatch plans and highlight every operational change."""
    if prev_plan is None:
        return []

    changes: List[PlanChangeItem] = []

    # 1. Urgency rank shifts (Req 08 & Req 07)
    if prev_incidents and new_incidents:
        prev_rank_map = {inc.id: (inc.urgency_rank, inc.urgency_score, inc.title) for inc in prev_incidents}
        for inc in new_incidents:
            if inc.id in prev_rank_map:
                old_rank, _, _ = prev_rank_map[inc.id]
                if old_rank != inc.urgency_rank:
                    direction = "rose" if inc.urgency_rank < old_rank else "shifted"
                    changes.append(
                        PlanChangeItem(
                            change_type="RANK_SHIFT",
                            incident_id=inc.id,
                            summary=f"Priority {direction} for {inc.title} (now #{inc.urgency_rank}, was #{old_rank})",
                            details="Dispatch queue reordered to reflect updated priority weights or incoming reports.",
                        )
                    )

    # 2. Allocation changes grouped by (incident_id, unit_type) slot
    def group_allocs(plan: DispatchPlan) -> Dict[str, List]:
        by_inc: Dict[str, List] = {}
        for a in plan.allocations:
            by_inc.setdefault(a.incident_id, []).append(a)
        return by_inc

    old_by_inc = group_allocs(prev_plan)
    new_by_inc = group_allocs(new_plan)

    all_inc_ids = sorted(set(old_by_inc.keys()) | set(new_by_inc.keys()))
    for inc_id in all_inc_ids:
        old_list = sorted(old_by_inc.get(inc_id, []), key=lambda a: (a.unit_type, a.unit_id))
        new_list = sorted(new_by_inc.get(inc_id, []), key=lambda a: (a.unit_type, a.unit_id))

        old_units = {a.unit_id: a for a in old_list}
        new_units = {a.unit_id: a for a in new_list}

        if not old_list and new_list:
            units_str = ", ".join(f"{a.unit_callsign} (~{a.eta_min:.0f} min)" for a in new_list)
            changes.append(
                PlanChangeItem(
                    change_type="ADDED",
                    incident_id=inc_id,
                    unit_id=new_list[0].unit_id,
                    summary=f"New dispatch plan prepared for {new_list[0].incident_title}",
                    details=f"Recommended action: mobilize {units_str} from remaining standby units while keeping district coverage protected.",
                )
            )
            continue

        if old_list and not new_list:
            changes.append(
                PlanChangeItem(
                    change_type="REMOVED",
                    incident_id=inc_id,
                    summary=f"Cleared pending recommendation for {old_list[0].incident_title}",
                    details="Emergency was dispatched/resolved or awaiting replacement availability.",
                )
            )
            continue

        if set(old_units.keys()) != set(new_units.keys()):
            removed = [old_units[k] for k in old_units if k not in new_units]
            added = [new_units[k] for k in new_units if k not in old_units]
            rem_str = ", ".join(f"{a.unit_callsign}" for a in removed) or "None"
            add_str = ", ".join(f"{a.unit_callsign} (~{a.eta_min:.0f} min)" for a in added) or "None"
            changes.append(
                PlanChangeItem(
                    change_type="UNIT_CHANGED",
                    incident_id=inc_id,
                    unit_id=added[0].unit_id if added else None,
                    summary=f"Updated unit assignment for {new_list[0].incident_title}",
                    details=f"Switched assignment from {rem_str} to {add_str} to maintain optimal road response.",
                )
            )

    # 3. Newly unmet demand alerts
    old_unmet = {u.incident_id: u for u in prev_plan.unmet_incidents}
    for u in new_plan.unmet_incidents:
        if u.incident_id not in old_unmet or u.missing_units != old_unmet[u.incident_id].missing_units:
            missing_desc = ", ".join(f"{k} ×{v}" for k, v in u.missing_units.items())
            changes.append(
                PlanChangeItem(
                    change_type="UNMET_ALERT",
                    incident_id=u.incident_id,
                    summary=f"Fleet capacity shortfall on {u.incident_title}",
                    details=f"Additional units needed: {missing_desc}. Nearby standby reserves are currently exhausted or out of range.",
                )
            )

    # 4. Standby relocation shifts
    old_reloc = {(r.unit_id, r.to_station) for r in prev_plan.relocations}
    for r in new_plan.relocations:
        if (r.unit_id, r.to_station) not in old_reloc:
            changes.append(
                PlanChangeItem(
                    change_type="RELOCATED",
                    unit_id=r.unit_id,
                    summary=f"Standby repositioning: {r.unit_callsign} to {r.to_zone}",
                    details=f"Moves an idle reserve unit closer to {r.to_zone} (~{r.eta_min:.0f} min travel) to keep response times protected.",
                )
            )

    return changes
