from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import numpy as np
from rapidfuzz import fuzz, process
from scipy.spatial import cKDTree


DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PLACES_PATH = DATA_DIR / "ap_places_gazetteer.json"
STREETS_PATH = DATA_DIR / "ap_streets_index.json"


# 10 strategic emergency coverage zones across Visakhapatnam & Vizianagaram districts
AP_COVERAGE_ZONES: List[Dict] = [
    {"zone": "KGH / Jagadamba / Beach Rd", "district": "Visakhapatnam", "lat": 17.7120, "lon": 83.3040, "demand_weight": 1.60},
    {"zone": "MVP / Dwaraka Nagar", "district": "Visakhapatnam", "lat": 17.7445, "lon": 83.3320, "demand_weight": 1.40},
    {"zone": "NAD / Airport Corridor", "district": "Visakhapatnam", "lat": 17.7455, "lon": 83.2314, "demand_weight": 1.35},
    {"zone": "Gajuwaka / Industrial Belt", "district": "Visakhapatnam", "lat": 17.6904, "lon": 83.2089, "demand_weight": 1.55},
    {"zone": "Madhurawada / Rushikonda (NH-16)", "district": "Visakhapatnam", "lat": 17.8135, "lon": 83.3563, "demand_weight": 1.30},
    {"zone": "Pendurthi / Sabbavaram", "district": "Visakhapatnam", "lat": 17.8012, "lon": 83.2064, "demand_weight": 1.10},
    {"zone": "Dakamarri / Tagarapuvalasa / Bheemili", "district": "Visakhapatnam", "lat": 17.9450, "lon": 83.4280, "demand_weight": 1.40},
    {"zone": "Kothavalasa / S.Kota Corridor", "district": "Vizianagaram", "lat": 17.8907, "lon": 83.1922, "demand_weight": 1.15},
    {"zone": "Bhogapuram / NH-16 Airport Zone", "district": "Vizianagaram", "lat": 18.0279, "lon": 83.4955, "demand_weight": 1.25},
    {"zone": "Vizianagaram Town / GGH / Nellimarla", "district": "Vizianagaram", "lat": 18.1095, "lon": 83.4010, "demand_weight": 1.50},
]

# Common spoken/abbreviated local aliases in Vizag & Vizianagaram
AP_ALIASES: Dict[str, str] = {
    "kgh": "King George Hospital (KGH)",
    "king george": "King George Hospital (KGH)",
    "jagadamba": "Jagadamba Junction",
    "rk beach": "Jagadamba Junction",
    "mvp": "MVP Colony",
    "nad": "NAD Junction",
    "nad kotha road": "NAD Junction",
    "gajuwaka": "Gajuwaka Junction",
    "steel plant": "Gajuwaka Junction",
    "madhurawada": "Madhurawada (NH-16)",
    "pm palem": "Madhurawada (NH-16)",
    "rushikonda": "Rushikonda",
    "gitam": "Rushikonda",
    "bheemili": "Bheemili (Bheemunipatnam)",
    "bheemunipatnam": "Bheemili (Bheemunipatnam)",
    "tagarapuvalasa": "Tagarapuvalasa Bridge (NH-16)",
    "chittivalasa": "Tagarapuvalasa Bridge (NH-16)",
    "raghu": "Raghu Engineering College (Dakamarri)",
    "raghu college": "Raghu Engineering College (Dakamarri)",
    "raghu engineering": "Raghu Engineering College (Dakamarri)",
    "dakamarri": "Raghu Engineering College (Dakamarri)",
    "pendurthi": "Pendurthi",
    "sabbavaram": "Sabbavaram",
    "vzm": "Vizianagaram RTC Complex / Fort",
    "vizianagaram": "Vizianagaram RTC Complex / Fort",
    "vizianagaram hospital": "Vizianagaram Government General Hospital (GGH)",
    "vizianagaram ggh": "Vizianagaram Government General Hospital (GGH)",
    "bhogapuram": "Bhogapuram (NH-16 Corridor)",
    "maddilapalem": "Maddilapalem",
    "siripuram": "Siripuram Junction",
    "duvvada": "Duvvada",
    "kurmannapalem": "Kurmannapalem",
    "simhachalam": "Simhachalam",
    "kothavalasa": "Kothavalasa",
    "kottavalasa": "Kothavalasa",
    "nellimarla": "Nellimarla",
    "skota": "Srungavarapukota (S.Kota)",
    "s kota": "Srungavarapukota (S.Kota)",
    "srungavarapukota": "Srungavarapukota (S.Kota)",
    "gajapathinagaram": "Gajapathinagaram",
    "cheepurupalli": "Cheepurupalli",
    "bobbili": "Bobbili",
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def assign_ap_zone(lat: float, lon: float) -> Tuple[str, str]:
    best = min(
        AP_COVERAGE_ZONES,
        key=lambda z: haversine_km(lat, lon, z["lat"], z["lon"]),
    )
    return str(best["zone"]), str(best["district"])


class APGazetteer:
    """Fast offline geocoder backed by 2,353 real OSM places and 568 named streets in Vizag & VZM."""

    def __init__(self) -> None:
        self.places: List[Dict] = []
        self.streets: List[Dict] = []
        self.name_to_record: Dict[str, Dict] = {}
        self.all_names: List[str] = []
        self.sensitive_places: List[Dict] = []
        self.sensitive_tree: Optional[cKDTree] = None
        self._load()

    def _load(self) -> None:
        if PLACES_PATH.exists():
            self.places = json.loads(PLACES_PATH.read_text(encoding="utf-8"))
        if STREETS_PATH.exists():
            self.streets = json.loads(STREETS_PATH.read_text(encoding="utf-8"))

        for p in self.places:
            nm = p["name"].strip()
            key = nm.lower()
            if key not in self.name_to_record:
                self.name_to_record[key] = p
                self.all_names.append(nm)

        for s in self.streets:
            nm = s["name"].strip()
            key = nm.lower()
            if key not in self.name_to_record:
                dist = "Vizianagaram" if s["lat"] >= 17.96 else "Visakhapatnam"
                self.name_to_record[key] = {**s, "category": "road", "district": dist}
                self.all_names.append(nm)

        # Build fast cKDTree over sensitive AP sites (hospitals, colleges, schools, hubs)
        self.sensitive_places = [
            p
            for p in self.places
            if p.get("category") in ("hospital", "college", "university", "station", "police", "fire_station")
            or any(kw in p.get("name", "").lower() for kw in ("school", "college", "hospital", "nh-16", "nh16", "highway", "junction"))
        ]
        if self.sensitive_places:
            coords = np.array([[float(p["lat"]), float(p["lon"])] for p in self.sensitive_places])
            self.sensitive_tree = cKDTree(coords)

    def check_vulnerable_proximity(
        self, lat: float, lon: float, radius_km: float = 0.6
    ) -> Tuple[bool, Optional[str]]:
        """Automatically detect if (lat, lon) lies near a school, college, hospital, or major junction."""
        if self.sensitive_tree is None or not self.sensitive_places:
            return False, None
        # Query k nearest candidates within ~0.01 deg and verify exact haversine
        dists, idxs = self.sensitive_tree.query([lat, lon], k=min(3, len(self.sensitive_places)))
        if np.ndim(idxs) == 0:
            idxs = [int(idxs)]
        best_dist = 999.0
        best_place: Optional[Dict] = None
        for idx in idxs:
            p = self.sensitive_places[int(idx)]
            d = haversine_km(lat, lon, float(p["lat"]), float(p["lon"]))
            if d < best_dist:
                best_dist = d
                best_place = p
        if best_place and best_dist <= radius_km:
            cat = str(best_place.get("category", "site")).replace("_", " ")
            return True, f"Within {best_dist:.2f} km of {best_place['name']} ({cat})"
        return False, None

    def resolve_location(
        self, text: str, location_hint: Optional[str] = None
    ) -> Tuple[float, float, str, str, str]:
        """
        Return (lat, lon, matched_place_name, district, confidence['HIGH'|'MEDIUM'|'LOW_NEEDS_REVIEW']).
        """
        candidates_text = f"{location_hint or ''} {text}".lower()
        cleaned = re.sub(r"[^a-z0-9\s\-]", " ", candidates_text)

        # 1. Exact local alias match (fastest & highest precision for AP slang/abbreviations)
        for alias, canonical in sorted(AP_ALIASES.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"\b{re.escape(alias)}\b", cleaned):
                rec = self.name_to_record.get(canonical.lower())
                if rec:
                    return (
                        float(rec["lat"]),
                        float(rec["lon"]),
                        rec["name"],
                        rec["district"],
                        "HIGH",
                    )

        # 2. Direct substring scan against curated / major towns & landmarks
        if location_hint and location_hint.strip():
            hint_l = location_hint.strip().lower()
            if hint_l in self.name_to_record:
                rec = self.name_to_record[hint_l]
                return float(rec["lat"]), float(rec["lon"]), rec["name"], rec["district"], "HIGH"

        # 3. Fuzzy match extracted phrase (or n-grams from text) against 2,900+ OSM places/streets
        if self.all_names:
            query = location_hint.strip() if (location_hint and len(location_hint.strip()) >= 3) else text
            # Check explicit prepositional phrases ("near X", "at X", "on X") first
            prep_matches = re.findall(
                r"(?:near|at|on|by|opposite|outside|towards)\s+([a-z0-9\s\-]{3,40})",
                cleaned,
            )
            probes = ([query] if query else []) + prep_matches
            best_score = 0.0
            best_match_name = ""
            for probe in probes:
                res = process.extractOne(probe.strip(), self.all_names, scorer=fuzz.WRatio)
                if res and res[1] > best_score:
                    best_score = float(res[1])
                    best_match_name = str(res[0])

            if best_score >= 76.0 and best_match_name.lower() in self.name_to_record:
                rec = self.name_to_record[best_match_name.lower()]
                conf = "HIGH" if best_score >= 86.0 else "MEDIUM"
                return float(rec["lat"]), float(rec["lon"]), rec["name"], rec["district"], conf

        # 4. Safe fallback center (Tagarapuvalasa / Madhurawada corridor) flagged LOW_NEEDS_REVIEW
        return 17.8135, 83.3563, "Unresolved Location (Default NH-16 Pin)", "Visakhapatnam", "LOW_NEEDS_REVIEW"


gazetteer = APGazetteer()
