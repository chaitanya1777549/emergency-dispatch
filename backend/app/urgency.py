from __future__ import annotations

from typing import Dict, List, Optional, Tuple
from .models import Incident, UrgencyWeights, WEIGHT_DOCUMENTATION


DEFAULT_WEIGHTS = UrgencyWeights()


def compute_raw_factors(inc: Incident) -> Dict[str, float]:
    """Return normalized [0.0, 1.0] component factors for an incident."""
    severity_f = max(0.0, min(1.0, inc.base_severity))
    people_f = min(1.0, inc.people_affected / 25.0)
    life_safety_f = min(1.0, people_f * 0.7 + (0.3 if inc.vulnerable_site else 0.0))
    wait_f = min(1.0, max(0.0, inc.wait_minutes) / 20.0)
    escalation_f = max(0.0, min(1.0, inc.escalation_risk))
    corroboration_f = min(1.0, max(0, inc.report_count - 1) / 4.0)

    return {
        "severity": round(severity_f, 4),
        "life_safety": round(life_safety_f, 4),
        "wait_time": round(wait_f, 4),
        "escalation": round(escalation_f, 4),
        "corroboration": round(corroboration_f, 4),
    }


def score_incident(inc: Incident, norm_weights: Dict[str, float]) -> Tuple[float, Dict[str, float]]:
    """Calculate weighted urgency score (0-100) and per-factor point contributions."""
    factors = compute_raw_factors(inc)
    contributions = {
        k: round(factors[k] * norm_weights[k] * 100.0, 2)
        for k in ("severity", "life_safety", "wait_time", "escalation", "corroboration")
    }
    total = round(sum(contributions.values()), 2)
    return total, contributions


def rank_incidents(
    incidents: List[Incident],
    weights: UrgencyWeights,
    baseline_ranks: Optional[Dict[str, int]] = None,
) -> List[Incident]:
    """Score and rank incidents; compute rank_delta relative to default weights (or previous ranks)."""
    norm_w = weights.normalized()

    if baseline_ranks is None:
        default_norm = DEFAULT_WEIGHTS.normalized()
        default_scored = []
        for inc in incidents:
            s, _ = score_incident(inc, default_norm)
            default_scored.append((inc.id, s, inc.wait_minutes))
        default_scored.sort(key=lambda x: (-x[1], -x[2], x[0]))
        baseline_ranks = {item[0]: idx + 1 for idx, item in enumerate(default_scored)}

    updated: List[Incident] = []
    for inc in incidents:
        total, contrib = score_incident(inc, norm_w)
        copy_inc = inc.model_copy(deep=True)
        copy_inc.urgency_score = total
        copy_inc.factor_breakdown = contrib
        updated.append(copy_inc)

    updated.sort(key=lambda x: (-x.urgency_score, -x.wait_minutes, x.id))
    for idx, inc in enumerate(updated):
        new_rank = idx + 1
        old_rank = baseline_ranks.get(inc.id, new_rank)
        inc.urgency_rank = new_rank
        inc.rank_delta = old_rank - new_rank  # positive = moved UP in priority

    return updated


def get_weight_documentation():
    return [doc.model_dump() for doc in WEIGHT_DOCUMENTATION]
