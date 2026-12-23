from __future__ import annotations

import math
from datetime import datetime
from typing import Dict, List, Tuple
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .models import Incident, RawCallerReport, UnitType


# Seattle demand zones for coverage & location tagging
SEATTLE_ZONES: List[Dict] = [
    {"zone": "Downtown / First Hill", "lat": 47.6080, "lon": -122.3320, "demand_weight": 1.6},
    {"zone": "Capitol Hill / Central", "lat": 47.6230, "lon": -122.3160, "demand_weight": 1.3},
    {"zone": "SODO / Georgetown", "lat": 47.5710, "lon": -122.3340, "demand_weight": 1.2},
    {"zone": "Ballard / Fremont", "lat": 47.6650, "lon": -122.3750, "demand_weight": 1.1},
    {"zone": "University District", "lat": 47.6610, "lon": -122.3130, "demand_weight": 1.25},
    {"zone": "Rainier Valley / Beacon", "lat": 47.5580, "lon": -122.2850, "demand_weight": 1.25},
    {"zone": "West Seattle", "lat": 47.5610, "lon": -122.3870, "demand_weight": 1.0},
]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def assign_zone(lat: float, lon: float) -> str:
    best = min(
        SEATTLE_ZONES,
        key=lambda z: haversine_km(lat, lon, z["lat"], z["lon"]),
    )
    return str(best["zone"])


INCIDENT_RULES: List[Tuple[Tuple[str, ...], Dict]] = [
    (
        ("cardiac", "arrest", "cpr", "unresponsive", "heart", "medic critical", "tri-med", "choking"),
        {
            "canonical_type": "Cardiac Arrest / Medic Critical",
            "base_severity": 1.0,
            "required_units": {"ALS": 1},
            "required_capacity": 2,
            "max_response_min": 6.5,
            "escalation_risk": 0.92,
        },
    ),
    (
        ("fire in building", "structure fire", "apartment fire", "flames", "2-alarm", "smoke inside", "house fire"),
        {
            "canonical_type": "Structure Fire",
            "base_severity": 0.92,
            "required_units": {"Engine": 2, "Ladder": 1, "ALS": 1},
            "required_capacity": 8,
            "max_response_min": 8.0,
            "escalation_risk": 0.90,
        },
    ),
    (
        ("hazmat", "gas leak", "chemical", "fuel spill", "toxic"),
        {
            "canonical_type": "Hazmat / Gas Leak",
            "base_severity": 0.88,
            "required_units": {"Hazmat": 1, "Engine": 1},
            "required_capacity": 4,
            "max_response_min": 9.0,
            "escalation_risk": 0.85,
        },
    ),
    (
        ("mvi", "collision", "pileup", "highway", "crash", "rollover", "motor vehicle", "trapped"),
        {
            "canonical_type": "Motor Vehicle Collision",
            "base_severity": 0.68,
            "required_units": {"Engine": 1, "BLS": 1},
            "required_capacity": 4,
            "max_response_min": 10.0,
            "escalation_risk": 0.62,
        },
    ),
    (
        ("brush fire", "car fire", "rubbish fire", "auto fire", "dumpster"),
        {
            "canonical_type": "Vehicle / Brush Fire",
            "base_severity": 0.58,
            "required_units": {"Engine": 1},
            "required_capacity": 2,
            "max_response_min": 11.0,
            "escalation_risk": 0.55,
        },
    ),
    (
        ("medic", "breathing", "stroke", "seizure", "chest pain", "overdose"),
        {
            "canonical_type": "ALS Medical Emergency",
            "base_severity": 0.82,
            "required_units": {"ALS": 1},
            "required_capacity": 2,
            "max_response_min": 7.5,
            "escalation_risk": 0.72,
        },
    ),
]

DEFAULT_RULE = {
    "canonical_type": "Aid Response (BLS)",
    "base_severity": 0.36,
    "required_units": {"BLS": 1},
    "required_capacity": 2,
    "max_response_min": 14.0,
    "escalation_risk": 0.25,
}


def classify_incident_text(text: str, incident_type_hint: str | None = None) -> Dict:
    combined = f"{incident_type_hint or ''} {text}".lower()
    for keywords, profile in INCIDENT_RULES:
        if any(kw in combined for kw in keywords):
            return {
                **profile,
                "required_units": dict(profile["required_units"]),
            }
    return {
        **DEFAULT_RULE,
        "required_units": dict(DEFAULT_RULE["required_units"]),
    }


def fuse_caller_reports(
    reports: List[RawCallerReport],
    max_distance_km: float = 0.30,
    max_time_sec: float = 300.0,
    min_text_sim: float = 0.20,
) -> List[Incident]:
    """Cluster duplicate 911 caller reports via spatial-temporal + TF-IDF similarity."""
    if not reports:
        return []

    texts = [f"{r.incident_type_hint or ''} {r.caller_text}" for r in reports]
    vectorizer = TfidfVectorizer(stop_words="english")
    tfidf = vectorizer.fit_transform(texts)
    sim_matrix = cosine_similarity(tfidf)

    times = []
    for r in reports:
        try:
            times.append(datetime.fromisoformat(r.timestamp_iso.replace("Z", "+00:00")))
        except ValueError:
            times.append(datetime.utcnow())

    n = len(reports)
    visited = [False] * n
    clusters: List[List[int]] = []

    for i in range(n):
        if visited[i]:
            continue
        visited[i] = True
        cluster = [i]
        queue = [i]
        while queue:
            cur = queue.pop(0)
            for j in range(n):
                if visited[j]:
                    continue
                dist = haversine_km(reports[cur].lat, reports[cur].lon, reports[j].lat, reports[j].lon)
                dt = abs((times[cur] - times[j]).total_seconds())
                txt_sim = float(sim_matrix[cur, j])
                same_hint = (
                    reports[cur].incident_type_hint
                    and reports[j].incident_type_hint
                    and reports[cur].incident_type_hint.lower() == reports[j].incident_type_hint.lower()
                )
                if dist <= max_distance_km and dt <= max_time_sec and (txt_sim >= min_text_sim or same_hint or dist <= 0.12):
                    visited[j] = True
                    cluster.append(j)
                    queue.append(j)
        clusters.append(cluster)

    fused: List[Incident] = []
    for idx, idxs in enumerate(clusters):
        grp = [reports[k] for k in idxs]
        lead = grp[0]
        combined_text = " | ".join(r.caller_text for r in grp)
        profile = classify_incident_text(combined_text, lead.incident_type_hint)
        avg_lat = sum(r.lat for r in grp) / len(grp)
        avg_lon = sum(r.lon for r in grp) / len(grp)
        max_people = max(r.people_affected for r in grp)
        vuln = any(r.vulnerable_site for r in grp)
        max_esc = max(profile["escalation_risk"], max(r.escalation_risk for r in grp))
        zone = assign_zone(avg_lat, avg_lon)

        req_units: Dict[UnitType, int] = dict(profile["required_units"])
        fused.append(
            Incident(
                id=f"INC-FUSED-{idx + 1:03d}",
                title=f"{profile['canonical_type']} ({len(grp)} calls fused)" if len(grp) > 1 else profile["canonical_type"],
                incident_type=profile["canonical_type"],
                address=f"{zone} ({avg_lat:.4f}, {avg_lon:.4f})",
                zone=zone,
                lat=round(avg_lat, 6),
                lon=round(avg_lon, 6),
                timestamp_iso=lead.timestamp_iso,
                source="FUSED_NLP" if len(grp) > 1 else "SIMULATED_INJECT",
                base_severity=profile["base_severity"],
                people_affected=max_people,
                vulnerable_site=vuln,
                wait_minutes=1.0,
                escalation_risk=max_esc,
                report_count=len(grp),
                fused_texts=[r.caller_text for r in grp],
                required_units=req_units,
                required_capacity=max(profile["required_capacity"], max_people),
                max_response_min=profile["max_response_min"],
            )
        )

    return fused
