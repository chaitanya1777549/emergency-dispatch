from __future__ import annotations

import hashlib
import json
import math
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from dotenv import load_dotenv
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from .ap_geocoder import assign_ap_zone, gazetteer, haversine_km
from .models import FusedReportDetail, Incident, RawCallerReport, UnitType


BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

AUDIO_CACHE: Dict[str, str] = {}

# Shared keep-alive HTTP connection pool avoids fresh TLS handshakes per Groq/Gemini call
_HTTP_POOL = httpx.Client(
    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
    timeout=12.0,
)

_AUDIO_MIME_MAP = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
}

AP_EMERGENCY_RULES: List[Tuple[Tuple[str, ...], Dict[str, Any]]] = [
    (
        ("cardiac", "heart attack", "arrest", "cpr", "unconscious", "unresponsive", "fainted", "choking", "collapsed"),
        {
            "canonical_type": "Cardiac Arrest / 108-ALS Critical",
            "base_severity": 1.0,
            "required_units": {"108-ALS": 1},
            "required_capacity": 2,
            "max_response_min": 8.0,
            "escalation_risk": 0.94,
        },
    ),
    (
        ("industrial fire", "factory fire", "building fire", "apartment fire", "warehouse fire", "godown fire", "shop fire", "fire accident", "caught fire", "short circuit", "flames", "house fire", "2-alarm", "fire in", "burning"),
        {
            "canonical_type": "Structure / Industrial Fire",
            "base_severity": 0.92,
            "required_units": {"AP-Engine": 2, "AP-Ladder": 1, "108-ALS": 1},
            "required_capacity": 8,
            "max_response_min": 10.0,
            "escalation_risk": 0.92,
        },
    ),
    (
        ("gas leak", "chemical", "hazmat", "ammonia", "toxic", "oil spill", "acid", "pharma"),
        {
            "canonical_type": "Hazmat / Chemical Leak",
            "base_severity": 0.90,
            "required_units": {"APSDMA-Hazmat": 1, "AP-Engine": 1, "108-ALS": 1},
            "required_capacity": 6,
            "max_response_min": 11.0,
            "escalation_risk": 0.90,
        },
    ),
    (
        ("pileup", "collision", "collided", "crash", "crashed", "accident", "acident", "bus", "lorry", "truck", "auto", "bike", "motorcycle", "highway", "nh-16", "nh16", "overturned", "hit", "knocked down", "run over"),
        {
            "canonical_type": "NH-16 / Road Accident",
            "base_severity": 0.68,
            "required_units": {"AP-Engine": 1, "108-BLS": 1},
            "required_capacity": 4,
            "max_response_min": 12.0,
            "escalation_risk": 0.65,
        },
    ),
    (
        ("flood", "cyclone", "waterlogging", "tree fell", "collapse", "electrocution", "rescue"),
        {
            "canonical_type": "Disaster / APSDMA Rescue",
            "base_severity": 0.78,
            "required_units": {"AP-Engine": 1, "108-ALS": 1},
            "required_capacity": 4,
            "max_response_min": 12.0,
            "escalation_risk": 0.75,
        },
    ),
    (
        ("breathing", "stroke", "seizure", "chest pain", "snakebite", "labour", "maternity"),
        {
            "canonical_type": "108-ALS Medical Emergency",
            "base_severity": 0.82,
            "required_units": {"108-ALS": 1},
            "required_capacity": 2,
            "max_response_min": 9.5,
            "escalation_risk": 0.74,
        },
    ),
]

DEFAULT_AP_RULE: Dict[str, Any] = {
    "canonical_type": "108-BLS Aid Response",
    "base_severity": 0.36,
    "required_units": {"108-BLS": 1},
    "required_capacity": 2,
    "max_response_min": 16.0,
    "escalation_risk": 0.25,
}


CANONICAL_PROFILES: Dict[str, Dict[str, Any]] = {
    profile["canonical_type"]: profile for _, profile in AP_EMERGENCY_RULES
}
CANONICAL_PROFILES[DEFAULT_AP_RULE["canonical_type"]] = DEFAULT_AP_RULE


def classify_ap_emergency(
    text: str, type_hint: Optional[str] = None, groq_category: Optional[str] = None
) -> Dict[str, Any]:
    combined = f"{type_hint or ''} {text}".lower()
    # Deterministic safety floor catches explicit critical terms first
    matched_rule: Optional[Dict[str, Any]] = None
    for keywords, profile in AP_EMERGENCY_RULES:
        if any(re.search(rf"\b{re.escape(kw)}\b", combined) for kw in keywords):
            matched_rule = {**profile, "required_units": dict(profile["required_units"])}
            break

    # If Groq returned a valid canonical category (including translated Telugu voice calls),
    # trust it unless a higher-severity deterministic safety rule fired
    if groq_category and groq_category in CANONICAL_PROFILES:
        g_prof = CANONICAL_PROFILES[groq_category]
        if matched_rule is None or g_prof["base_severity"] >= matched_rule["base_severity"]:
            return {**g_prof, "required_units": dict(g_prof["required_units"])}

    if matched_rule is not None:
        return matched_rule
    return {**DEFAULT_AP_RULE, "required_units": dict(DEFAULT_AP_RULE["required_units"])}


def transcribe_audio_bytes(
    filename: str, content: bytes
) -> Tuple[str, str]:
    """
    Transcribe emergency audio via Groq whisper-large-v3-turbo (with SHA-256 cache).
    Returns (transcript_text, engine_used).
    """
    digest = hashlib.sha256(content).hexdigest()[:16]
    if digest in AUDIO_CACHE:
        return AUDIO_CACHE[digest], "Groq whisper-large-v3-turbo (cached)"

    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    model = os.getenv("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo").strip()

    if not groq_key:
        # Clean offline fallback notice from filename if no API key configured
        stem = Path(filename).stem.replace("_", " ").replace("-", " ")
        fallback = f"Emergency call audio ({stem}) — set GROQ_API_KEY in backend/.env for live Whisper transcription."
        return fallback, "Offline Audio Fallback (no GROQ_API_KEY)"

    ext = Path(filename).suffix.lower()
    mime = _AUDIO_MIME_MAP.get(ext, "application/octet-stream")
    try:
        resp = _HTTP_POOL.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {groq_key}"},
            files={"file": (filename, content, mime)},
            data={
                "model": model,
                "temperature": "0.0",
                "response_format": "json",
                "prompt": "Emergency 108/101 call in Visakhapatnam and Vizianagaram, Andhra Pradesh (English or Telugu). Places: NH-16, Madhurawada, PM Palem, Dakamarri, Raghu Engineering College, Tagarapuvalasa, Chittivalasa, Gajuwaka, KGH, Jagadamba, MVP Colony, NAD Junction, Maddilapalem, Siripuram, Duvvada, Bhogapuram, Kothavalasa, Bheemili, Vizianagaram.",
            },
            timeout=12.0,
        )
        resp.raise_for_status()
        txt = str(resp.json().get("text", "")).strip()
        if txt:
            AUDIO_CACHE[digest] = txt
            return txt, f"Groq {model}"
    except Exception as exc:
        stem = Path(filename).stem.replace("_", " ").replace("-", " ")
        return f"Emergency audio clip ({stem}) [ASR fallback: {type(exc).__name__}]", "Offline Audio Fallback"

    return f"Emergency call ({filename})", "Offline Audio Fallback"


def transcribe_batch_parallel(files: List[Tuple[str, bytes]]) -> List[Tuple[str, str]]:
    if not files:
        return []
    with ThreadPoolExecutor(max_workers=min(6, len(files))) as pool:
        return list(pool.map(lambda item: transcribe_audio_bytes(item[0], item[1]), files))


def extract_entities_with_groq(text: str) -> Tuple[Dict[str, Any], str]:
    """
    Use Groq openai/gpt-oss-20b in JSON mode to extract canonical_category, location_phrase,
    people_affected, vulnerable_site, and escalation_risk (works for English, Telugu, or Tenglish).
    """
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    model = os.getenv("GROQ_TRIAGE_MODEL", "openai/gpt-oss-20b").strip()
    valid_cats = ", ".join(CANONICAL_PROFILES.keys())

    if groq_key:
        prompt = (
            "Extract emergency dispatch JSON from this Andhra Pradesh (Visakhapatnam/Vizianagaram) 108/101 voice call or message.\n"
            "The call may be in English, Telugu, or mixed Telugu-English.\n"
            f"Choose canonical_category STRICTLY from: [{valid_cats}].\n"
            "Return ONLY valid JSON with keys: "
            "canonical_category (string), incident_type (string), location_phrase (string), "
            "english_summary (short 1-line English summary), "
            "people_affected (int >=1), vulnerable_site (bool), escalation_risk (float 0..1).\n"
            f"Call text: {text}"
        )
        try:
            payload = {
                "model": model,
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": prompt}],
            }
            resp = _HTTP_POOL.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {groq_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=5.0,
            )
            if resp.status_code == 404 and model != "openai/gpt-oss-20b":
                model = "openai/gpt-oss-20b"
                payload["model"] = model
                resp = _HTTP_POOL.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=5.0,
                )
            resp.raise_for_status()
            raw_json = resp.json()["choices"][0]["message"]["content"]
            parsed = json.loads(raw_json)
            return {
                "canonical_category": str(parsed.get("canonical_category", "")),
                "incident_type": str(parsed.get("incident_type", "")),
                "location_phrase": str(parsed.get("location_phrase", "")),
                "english_summary": str(parsed.get("english_summary", "")).strip(),
                "people_affected": max(1, int(parsed.get("people_affected", 1))),
                "vulnerable_site": bool(parsed.get("vulnerable_site", False)),
                "escalation_risk": max(0.0, min(1.0, float(parsed.get("escalation_risk", 0.5)))),
            }, f"Groq {model}"
        except Exception:
            pass

    # Deterministic local regex fallback
    prof = classify_ap_emergency(text)
    nums = [int(m) for m in re.findall(r"\b(\d{1,2})\s*(?:people|persons|injured|students|workers|cars|vehicles)\b", text.lower())]
    people = max(nums) if nums else 1
    vuln = any(w in text.lower() for w in ("school", "college", "hospital", "highway", "nh-16", "nh16", "campus", "market", "junction"))
    return {
        "canonical_category": prof["canonical_type"],
        "incident_type": prof["canonical_type"],
        "location_phrase": "",
        "english_summary": "",
        "people_affected": people,
        "vulnerable_site": vuln,
        "escalation_risk": prof["escalation_risk"],
    }, "Local Deterministic Triage Fallback"


def _gemini_batch_embeddings(texts: List[str]) -> Tuple[Optional[List[List[float]]], str]:
    """Fetch semantic embeddings for all texts in 1 batched Gemini API call (with 3.0s timeout)."""
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not gemini_key or not texts:
        return None, "Local TF-IDF + BM25 Fallback"

    model = os.getenv("GEMINI_EMBED_MODEL", "text-embedding-004").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents?key={gemini_key}"
    requests_payload = [
        {"model": f"models/{model}", "content": {"parts": [{"text": t}]}}
        for t in texts
    ]
    try:
        resp = _HTTP_POOL.post(url, json={"requests": requests_payload}, timeout=4.0)
        if resp.status_code == 404 and model != "gemini-embedding-001":
            # Fallback to gemini-embedding-001 if text-embedding-004 isn't active on key
            model = "gemini-embedding-001"
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents?key={gemini_key}"
            requests_payload = [
                {"model": f"models/{model}", "content": {"parts": [{"text": t}]}}
                for t in texts
            ]
            resp = _HTTP_POOL.post(url, json={"requests": requests_payload}, timeout=4.0)
        resp.raise_for_status()
        embs = [item["values"] for item in resp.json()["embeddings"]]
        return embs, f"Gemini {model}"
    except Exception:
        return None, "Local TF-IDF + BM25 Fallback"


def _cosine_matrix(vectors: List[List[float]]) -> List[List[float]]:
    n = len(vectors)
    norms = [math.sqrt(sum(v * v for v in vec)) or 1.0 for vec in vectors]
    mat = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i == j:
                mat[i][j] = 1.0
            else:
                dot = sum(a * b for a, b in zip(vectors[i], vectors[j]))
                mat[i][j] = max(0.0, dot / (norms[i] * norms[j]))
    return mat


def _bm25_matrix(texts: List[str]) -> List[List[float]]:
    tokenized = [re.findall(r"[a-z0-9\-]+", t.lower()) or ["empty"] for t in texts]
    n = len(tokenized)
    if n <= 1:
        return [[1.0]] * n
    bm25 = BM25Okapi(tokenized)
    raw_scores = [bm25.get_scores(toks).tolist() for toks in tokenized]
    mat = [[0.0] * n for _ in range(n)]
    for i in range(n):
        diag = max(1e-6, raw_scores[i][i])
        for j in range(n):
            mat[i][j] = 1.0 if i == j else max(0.0, min(1.0, raw_scores[i][j] / diag))
    return mat


def enrich_and_fuse_reports(
    reports: List[RawCallerReport],
    max_distance_km: float = 0.55,
    max_time_sec: float = 360.0,
    min_hybrid_sim: float = 0.30,
) -> Tuple[List[Incident], str, str]:
    """
    1. Extract entities + fuzzy-geocode spoken/typed AP locations.
    2. Compute Hybrid Similarity = 0.65 * Semantic(Gemini or TF-IDF) + 0.35 * BM25.
    3. Cluster reports matching (distance <= 550m AND time <= 6m AND category-compatible AND hybrid_sim).
    Returns (canonical_incidents, triage_engine_label, similarity_engine_label).
    """
    if not reports:
        return [], "None", "None"

    enriched: List[Dict[str, Any]] = []
    triage_engines = set()

    if len(reports) > 1:
        with ThreadPoolExecutor(max_workers=min(6, len(reports))) as pool:
            extracted_list = list(pool.map(lambda rep: extract_entities_with_groq(rep.caller_text), reports))
    else:
        extracted_list = [extract_entities_with_groq(reports[0].caller_text)]

    for r, (extracted, t_eng) in zip(reports, extracted_list):
        triage_engines.add(t_eng)
        eng_sum = extracted.get("english_summary", "").strip()
        searchable_text = f"{eng_sum} {r.caller_text}".strip() if eng_sum else r.caller_text
        loc_phrase = r.location_phrase or extracted["location_phrase"]
        prof = classify_ap_emergency(
            searchable_text,
            r.incident_type_hint or extracted["incident_type"],
            groq_category=extracted.get("canonical_category"),
        )

        sp_lat, sp_lon, sp_place, sp_dist, sp_conf = gazetteer.resolve_location(
            searchable_text, loc_phrase
        )
        in_ap_bounds = (
            r.lat is not None
            and r.lon is not None
            and 17.45 <= r.lat <= 18.75
            and 82.90 <= r.lon <= 83.85
        )
        if sp_conf == "HIGH":
            # Caller named an explicit Visakhapatnam/Vizianagaram landmark in speech
            lat, lon, matched_place, district, loc_conf = sp_lat, sp_lon, sp_place, sp_dist, "HIGH"
        elif in_ap_bounds:
            # Caller panicked without naming a street -> automatic Phone GPS takes over!
            lat, lon = float(r.lat), float(r.lon)  # type: ignore[arg-type]
            matched_place = loc_phrase or f"Live Phone GPS ({lat:.4f}, {lon:.4f})"
            _, district = assign_ap_zone(lat, lon)
            loc_conf = "HIGH"
        elif r.lat is not None and r.lon is not None:
            lat, lon, matched_place, district, loc_conf = sp_lat, sp_lon, sp_place, sp_dist, sp_conf
        else:
            lat, lon, matched_place, district, loc_conf = sp_lat, sp_lon, sp_place, sp_dist, sp_conf

        osm_vuln, osm_vuln_reason = gazetteer.check_vulnerable_proximity(lat, lon)
        zone, zone_dist = assign_ap_zone(lat, lon)
        display_text = (
            f"{eng_sum} [Original: {r.caller_text}]"
            if eng_sum and any(ord(ch) > 127 for ch in r.caller_text)
            else r.caller_text
        )
        enriched.append(
            {
                "report": r.model_copy(update={"caller_text": display_text}),
                "searchable_text": searchable_text,
                "profile": prof,
                "lat": lat,
                "lon": lon,
                "matched_place": matched_place,
                "district": zone_dist if district not in ("Visakhapatnam", "Vizianagaram") else district,
                "zone": zone,
                "loc_conf": loc_conf,
                "people": max(r.people_affected, extracted["people_affected"]),
                "vuln": bool(r.vulnerable_site or extracted["vulnerable_site"] or osm_vuln),
                "vuln_reason": osm_vuln_reason,
                "esc": max(r.escalation_risk, prof["escalation_risk"], extracted["escalation_risk"]),
            }
        )

    texts = [
        f"{e['report'].incident_type_hint or ''} {e['matched_place']} {e['searchable_text']}"
        for e in enriched
    ]

    # Hybrid semantic + BM25 matrix
    embs, sim_engine = _gemini_batch_embeddings(texts)
    if embs is not None:
        sem_mat = _cosine_matrix(embs)
        sim_label = f"{sim_engine} + BM25"
    else:
        vec = TfidfVectorizer(stop_words="english")
        tfidf = vec.fit_transform(texts)
        sem_mat = cosine_similarity(tfidf).tolist()
        sim_label = "TF-IDF + BM25 (Offline Fallback)"

    bm25_mat = _bm25_matrix(texts)
    n = len(enriched)
    hybrid_mat = [
        [0.65 * sem_mat[i][j] + 0.35 * bm25_mat[i][j] for j in range(n)]
        for i in range(n)
    ]

    times: List[datetime] = []
    for e in enriched:
        try:
            times.append(datetime.fromisoformat(e["report"].timestamp_iso.replace("Z", "+00:00")))
        except ValueError:
            times.append(datetime.now(timezone.utc))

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
                ei, ej = enriched[cur], enriched[j]
                dist_km = haversine_km(ei["lat"], ei["lon"], ej["lat"], ej["lon"])
                dt_s = abs((times[cur] - times[j]).total_seconds())
                same_cat = ei["profile"]["canonical_type"] == ej["profile"]["canonical_type"]
                h_sim = hybrid_mat[cur][j]

                # Category compatibility: avoid merging cardiac arrest with building fire at same intersection
                if dist_km <= max_distance_km and dt_s <= max_time_sec:
                    if same_cat or (h_sim >= min_hybrid_sim and abs(ei["profile"]["base_severity"] - ej["profile"]["base_severity"]) <= 0.35):
                        visited[j] = True
                        cluster.append(j)
                        queue.append(j)
        clusters.append(cluster)

    fused_incidents: List[Incident] = []
    for idx, idxs in enumerate(clusters):
        grp = [enriched[k] for k in idxs]
        # Pick highest-severity profile in cluster
        lead = max(grp, key=lambda g: g["profile"]["base_severity"])
        prof = lead["profile"]
        avg_lat = round(sum(g["lat"] for g in grp) / len(grp), 6)
        avg_lon = round(sum(g["lon"] for g in grp) / len(grp), 6)
        zone, dist_name = assign_ap_zone(avg_lat, avg_lon)
        max_people = max(g["people"] for g in grp)
        vuln = any(g["vuln"] for g in grp)
        vuln_reasons = [g["vuln_reason"] for g in grp if g.get("vuln_reason")]
        max_esc = max(g["esc"] for g in grp)

        confs = [g["loc_conf"] for g in grp]
        best_conf = "HIGH" if "HIGH" in confs else ("MEDIUM" if "MEDIUM" in confs else "LOW_NEEDS_REVIEW")
        has_audio = any(g["report"].source_channel in ("AUDIO_WHISPER", "LIVE_MIC", "MOBILE_SOS") for g in grp)

        req_units: Dict[UnitType, int] = dict(prof["required_units"])
        fused_incidents.append(
            Incident(
                id=f"AP-INC-{idx + 1:03d}",
                title=f"{prof['canonical_type']} @ {lead['matched_place']}",
                incident_type=prof["canonical_type"],
                address=lead["matched_place"],
                district=dist_name,  # type: ignore[arg-type]
                zone=zone,
                lat=avg_lat,
                lon=avg_lon,
                location_confidence=best_conf,  # type: ignore[arg-type]
                timestamp_iso=lead["report"].timestamp_iso,
                source="AUDIO_FUSED" if has_audio else "TEXT_INTAKE",
                base_severity=prof["base_severity"],
                people_affected=max_people,
                vulnerable_site=vuln,
                vulnerable_reason=vuln_reasons[0] if vuln_reasons else None,
                wait_minutes=1.0,
                escalation_risk=max_esc,
                report_count=len(grp),
                fused_texts=[g["report"].caller_text for g in grp],
                fused_reports=[
                    FusedReportDetail(
                        report_id=g["report"].report_id,
                        caller_text=g["report"].caller_text,
                        extracted_location=g["matched_place"],
                        audio_filename=g["report"].audio_filename,
                        audio_url=g["report"].audio_url,
                        source_channel=g["report"].source_channel,
                        timestamp_iso=g["report"].timestamp_iso,
                    )
                    for g in grp
                ],
                required_units=req_units,
                required_capacity=max(prof["required_capacity"], min(10, max_people)),
                max_response_min=prof["max_response_min"],
            )
        )

    triage_label = ", ".join(sorted(triage_engines))
    return fused_incidents, triage_label, sim_label
