from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Dict, List, Tuple

from .ai_intake import classify_ap_emergency, enrich_and_fuse_reports
from .ap_geocoder import assign_ap_zone, gazetteer
from .models import FusedReportDetail, Incident, RawCallerReport, ResourceUnit


DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PLACES_PATH = DATA_DIR / "ap_places_gazetteer.json"


# Real Visakhapatnam & Vizianagaram emergency station & hospital hubs
AP_STATIONS = [
    {"id": "ST-KGH", "name": "Visakhapatnam Central Fire / KGH Hub", "district": "Visakhapatnam", "zone": "KGH / Jagadamba / Beach Rd", "lat": 17.7107, "lon": 83.3065},
    {"id": "ST-MVP", "name": "MVP Colony / Dwaraka 108 Hub", "district": "Visakhapatnam", "zone": "MVP / Dwaraka Nagar", "lat": 17.7445, "lon": 83.3374},
    {"id": "ST-NAD", "name": "NAD Junction / Airport Fire Hub", "district": "Visakhapatnam", "zone": "NAD / Airport Corridor", "lat": 17.7455, "lon": 83.2314},
    {"id": "ST-GAJ", "name": "Pedda Gantyada / Gajuwaka Fire Station", "district": "Visakhapatnam", "zone": "Gajuwaka / Industrial Belt", "lat": 17.6852, "lon": 83.2041},
    {"id": "ST-MAD", "name": "Madhurawada NH-16 108 Hub", "district": "Visakhapatnam", "zone": "Madhurawada / Rushikonda (NH-16)", "lat": 17.8135, "lon": 83.3563},
    {"id": "ST-PEN", "name": "Sabbavaram / Pendurthi Fire Hub", "district": "Visakhapatnam", "zone": "Pendurthi / Sabbavaram", "lat": 17.8012, "lon": 83.2064},
    {"id": "ST-TAG", "name": "Chittivalasa / Tagarapuvalasa Fire Hub", "district": "Visakhapatnam", "zone": "Dakamarri / Tagarapuvalasa / Bheemili", "lat": 17.9347, "lon": 83.4375},
    {"id": "ST-KOT", "name": "Kottavalasa Fire Station", "district": "Vizianagaram", "zone": "Kothavalasa / S.Kota Corridor", "lat": 17.8907, "lon": 83.1922},
    {"id": "ST-BHO", "name": "Bhogapuram NH-16 Corridor Hub", "district": "Vizianagaram", "zone": "Bhogapuram / NH-16 Airport Zone", "lat": 18.0279, "lon": 83.4955},
    {"id": "ST-VZM", "name": "Vizianagaram GGH / Fort Fire Hub", "district": "Vizianagaram", "zone": "Vizianagaram Town / GGH / Nellimarla", "lat": 18.1066, "lon": 83.4048},
]


def _enrich_station_coords_from_osm() -> Dict[str, Dict]:
    stations = {s["id"]: dict(s) for s in AP_STATIONS}
    if not PLACES_PATH.exists():
        return stations
    try:
        places = json.loads(PLACES_PATH.read_text(encoding="utf-8"))
        fire_osm = [p for p in places if p["category"] == "fire_station"]
        match_rules = {
            "ST-KGH": "visakhapatnam central",
            "ST-GAJ": "pedda gantyada",
            "ST-TAG": "chittivalasa",
            "ST-KOT": "kottavalasa",
        }
        for st_id, kw in match_rules.items():
            for p in fire_osm:
                if kw in p["name"].lower():
                    stations[st_id]["lat"] = p["lat"]
                    stations[st_id]["lon"] = p["lon"]
                    break
    except Exception:
        pass
    return stations


def build_ap_fleet() -> List[ResourceUnit]:
    stations = _enrich_station_coords_from_osm()
    fleet_spec = [
        # 108 EMRI ALS Ambulances (Cardiac & Critical Trauma)
        ("VSP-ALS-01", "108-ALS-KGH", "108-ALS", "ST-KGH", 2, 24.0),
        ("VSP-ALS-02", "108-ALS-MVP", "108-ALS", "ST-MVP", 2, 24.0),
        ("VSP-ALS-03", "108-ALS-GAJ", "108-ALS", "ST-GAJ", 2, 25.0),
        ("VSP-ALS-04", "108-ALS-MAD", "108-ALS", "ST-MAD", 2, 26.0),
        ("VSP-ALS-05", "108-ALS-TAG", "108-ALS", "ST-TAG", 2, 26.0),
        ("VZM-ALS-01", "108-ALS-VZM", "108-ALS", "ST-VZM", 2, 28.0),
        ("VZM-ALS-02", "108-ALS-BHO", "108-ALS", "ST-BHO", 2, 26.0),
        # 108 EMRI BLS Ambulances (Basic Trauma & Road-Accident Support)
        ("VSP-BLS-01", "108-BLS-NAD", "108-BLS", "ST-NAD", 3, 22.0),
        ("VSP-BLS-02", "108-BLS-PEN", "108-BLS", "ST-PEN", 3, 24.0),
        ("VSP-BLS-03", "108-BLS-KGH", "108-BLS", "ST-KGH", 3, 24.0),
        ("VZM-BLS-01", "108-BLS-KOT", "108-BLS", "ST-KOT", 3, 26.0),
        ("VZM-BLS-02", "108-BLS-VZM", "108-BLS", "ST-VZM", 3, 28.0),
        # AP State Fire & Disaster Response Engines (Water Tenders)
        ("VSP-ENG-01", "AP-Fire-KGH1", "AP-Engine", "ST-KGH", 4, 24.0),
        ("VSP-ENG-02", "AP-Fire-MVP1", "AP-Engine", "ST-MVP", 4, 24.0),
        ("VSP-ENG-03", "AP-Fire-GAJ1", "AP-Engine", "ST-GAJ", 4, 25.0),
        ("VSP-ENG-04", "AP-Fire-MAD1", "AP-Engine", "ST-MAD", 4, 25.0),
        ("VSP-ENG-05", "AP-Fire-TAG1", "AP-Engine", "ST-TAG", 4, 25.0),
        ("VZM-ENG-01", "AP-Fire-KOT1", "AP-Engine", "ST-KOT", 4, 26.0),
        ("VZM-ENG-02", "AP-Fire-VZM1", "AP-Engine", "ST-VZM", 4, 28.0),
        # Hydraulic Ladder / High-Rise Rescue
        ("VSP-LAD-01", "AP-Ladder-Vizag", "AP-Ladder", "ST-KGH", 4, 26.0),
        ("VZM-LAD-01", "AP-Ladder-VZM", "AP-Ladder", "ST-VZM", 4, 28.0),
        # APSDMA Industrial Hazmat Vans
        ("VSP-HAZ-01", "APSDMA-Hazmat-Gajuwaka", "APSDMA-Hazmat", "ST-GAJ", 4, 30.0),
        ("VSP-HAZ-02", "APSDMA-Hazmat-Central", "APSDMA-Hazmat", "ST-NAD", 4, 32.0),
    ]

    units: List[ResourceUnit] = []
    for uid, callsign, utype, st_id, cap, max_km in fleet_spec:
        st = stations[st_id]
        units.append(
            ResourceUnit(
                id=uid,
                callsign=callsign,
                unit_type=utype,  # type: ignore[arg-type]
                station_id=st_id,
                station_name=st["name"],
                district=st["district"],  # type: ignore[arg-type]
                zone=st["zone"],
                lat=st["lat"],
                lon=st["lon"],
                capacity=cap,
                max_travel_km=max_km,
                status="AVAILABLE",
            )
        )
    return units


def get_ap_scenario_catalog() -> List[Dict]:
    return [
        {
            "id": "vizag_vzm_surge",
            "name": "Sample Surge: Vizag–Vizianagaram (6 Incidents)",
            "description": "Modeled AP sample surge spanning Gajuwaka Industrial, KGH, NH-16, Dakamarri/Raghu, and Vizianagaram.",
        },
        {
            "id": "dakamarri_coverage_paradox",
            "name": "Sample: Border Coverage Paradox (Raghu/Tagarapuvalasa)",
            "description": "Demonstrates holding NH-16 border ALS coverage intact instead of pulling Madhurawada into a minor call.",
        },
        {
            "id": "multi_caller_nh16_burst",
            "name": "Sample: 5-Call NH-16 Burst (NLP Fusion)",
            "description": "5 modeled caller reports fused via Gemini Embeddings + BM25 + AP Gazetteer into 2 canonical incidents.",
        },
        {
            "id": "live_standby_empty",
            "name": "24/7 Clean Standby (Empty Queue — Live Intake Only)",
            "description": "Starts with 0 sample incidents and all 21 AP units ready; populate live from /intake or CSV upload.",
        },
    ]


def load_ap_scenario(scenario_id: str) -> Tuple[List[Incident], List[ResourceUnit], str]:
    fleet = build_ap_fleet()

    if scenario_id == "live_standby_empty":
        return [], fleet, "24/7 Live Standby: 0 sample incidents. Send voice recordings, text, or CSV from Intake Portal."

    if scenario_id == "dakamarri_coverage_paradox":
        # Simulate KGH ALS busy at hospital, testing whether MVP/Madhurawada covers properly
        for u in fleet:
            if u.id == "VSP-ALS-01":
                u.status = "UNAVAILABLE"
                u.unavailable_reason = "Busy on KGH ICU transfer"

        incidents = [
            Incident(
                id="AP-CPX-01",
                title="108-ALS Breathing Distress @ Rushikonda Beach Rd",
                incident_type="108-ALS Medical Emergency",
                address="Rushikonda",
                district="Visakhapatnam",
                zone="Madhurawada / Rushikonda (NH-16)",
                lat=17.7824,
                lon=83.3854,
                location_confidence="HIGH",
                timestamp_iso="2026-03-14T17:30:00Z",
                source="AP_SCENARIO",
                base_severity=0.72,
                people_affected=1,
                vulnerable_site=False,
                wait_minutes=3.0,
                escalation_risk=0.45,
                report_count=1,
                fused_texts=["Patient with breathing difficulty near Rushikonda IT Park"],
                fused_reports=[
                    FusedReportDetail(
                        report_id="R-CPX-1",
                        caller_text="Patient with breathing difficulty near Rushikonda IT Park",
                        extracted_location="Rushikonda",
                        source_channel="SCENARIO",
                        timestamp_iso="2026-03-14T17:30:00Z",
                    )
                ],
                required_units={"108-ALS": 1},
                required_capacity=2,
                max_response_min=11.0,
            ),
            Incident(
                id="AP-CPX-02",
                title="NH-16 Bus-Lorry Collision @ Tagarapuvalasa Bridge",
                incident_type="NH-16 / Road Accident",
                address="Tagarapuvalasa Bridge (NH-16)",
                district="Visakhapatnam",
                zone="Dakamarri / Tagarapuvalasa / Bheemili",
                lat=17.9347,
                lon=83.4375,
                location_confidence="HIGH",
                timestamp_iso="2026-03-14T17:31:00Z",
                source="AP_SCENARIO",
                base_severity=0.68,
                people_affected=7,
                vulnerable_site=True,
                wait_minutes=5.0,
                escalation_risk=0.68,
                report_count=3,
                fused_texts=[
                    "RTC bus rear-ended lorry near Tagarapuvalasa Gosthani bridge on NH-16",
                    "Traffic jammed across Tagarapuvalasa bridge, 7 passengers hurt",
                    "Need ambulance and fire truck on NH-16 Tagarapuvalasa",
                ],
                required_units={"AP-Engine": 1, "108-BLS": 1},
                required_capacity=6,
                max_response_min=12.0,
            ),
            Incident(
                id="AP-CPX-03",
                title="Campus Cardiac Emergency @ Raghu Engineering College (Dakamarri)",
                incident_type="Cardiac Arrest / 108-ALS Critical",
                address="Raghu Engineering College (Dakamarri)",
                district="Visakhapatnam",
                zone="Dakamarri / Tagarapuvalasa / Bheemili",
                lat=17.9682,
                lon=83.4126,
                location_confidence="HIGH",
                timestamp_iso="2026-03-14T17:32:00Z",
                source="AP_SCENARIO",
                base_severity=1.0,
                people_affected=1,
                vulnerable_site=True,
                wait_minutes=1.0,
                escalation_risk=0.95,
                report_count=2,
                fused_texts=["Faculty member collapsed at Raghu Engineering College Dakamarri, CPR started"],
                required_units={"108-ALS": 1},
                required_capacity=2,
                max_response_min=14.0,
            ),
        ]
        return incidents, fleet, "AP Inter-District Corridor: tests protecting Madhurawada/VZM ALS coverage for Raghu/Tagarapuvalasa."

    if scenario_id == "multi_caller_nh16_burst":
        raw = [
            RawCallerReport(
                report_id="AP-CALL-1",
                caller_text="Major 4-car highway pileup on NH-16 near Madhurawada Cricket Stadium!",
                location_phrase="Madhurawada",
                timestamp_iso="2026-03-14T17:40:00Z",
                people_affected=6,
                vulnerable_site=True,
                escalation_risk=0.72,
                source_channel="TEXT_FORM",
            ),
            RawCallerReport(
                report_id="AP-CALL-2",
                caller_text="Multiple cars smashed on National Highway 16 Madhurawada, ambulance needed fast",
                location_phrase="Madhurawada (NH-16)",
                timestamp_iso="2026-03-14T17:40:40Z",
                people_affected=8,
                vulnerable_site=True,
                escalation_risk=0.75,
                source_channel="TEXT_FORM",
            ),
            RawCallerReport(
                report_id="AP-CALL-3",
                caller_text="Overturned car blocking lanes at PM Palem Madhurawada NH16",
                location_phrase="PM Palem",
                timestamp_iso="2026-03-14T17:41:10Z",
                people_affected=7,
                vulnerable_site=True,
                escalation_risk=0.70,
                source_channel="TEXT_FORM",
            ),
            RawCallerReport(
                report_id="AP-CALL-4",
                caller_text="Elderly person collapsed outside Jagadamba Junction near KGH, doing CPR",
                location_phrase="Jagadamba Junction",
                timestamp_iso="2026-03-14T17:41:30Z",
                people_affected=1,
                vulnerable_site=True,
                escalation_risk=0.95,
                source_channel="TEXT_FORM",
            ),
            RawCallerReport(
                report_id="AP-CALL-5",
                caller_text="Unresponsive cardiac patient near KGH Jagadamba road, needs 108 ALS immediately",
                location_phrase="KGH",
                timestamp_iso="2026-03-14T17:42:00Z",
                people_affected=1,
                vulnerable_site=True,
                escalation_risk=0.95,
                source_channel="TEXT_FORM",
            ),
        ]
        fused, _, _ = enrich_and_fuse_reports(raw)
        return fused, fleet, f"Fused {len(raw)} AP caller reports into {len(fused)} canonical emergencies."

    # Default: vizag_vzm_surge
    incidents = [
        Incident(
            id="AP-INC-101",
            title="Industrial Ammonia Gas Leak @ Gajuwaka Auto Nagar",
            incident_type="Hazmat / Chemical Leak",
            address="Gajuwaka Junction",
            district="Visakhapatnam",
            zone="Gajuwaka / Industrial Belt",
            lat=17.6904,
            lon=83.2089,
            location_confidence="HIGH",
            timestamp_iso="2026-03-14T17:25:00Z",
            source="AP_SCENARIO",
            base_severity=0.90,
            people_affected=18,
            vulnerable_site=True,
            wait_minutes=3.0,
            escalation_risk=0.92,
            report_count=4,
            fused_texts=[
                "Pungent ammonia gas leak near Gajuwaka industrial unit",
                "Workers coughing, evacuating road near Gajuwaka Junction",
            ],
            required_units={"APSDMA-Hazmat": 1, "AP-Engine": 1, "108-ALS": 1},
            required_capacity=8,
            max_response_min=11.0,
        ),
        Incident(
            id="AP-INC-102",
            title="Cardiac Arrest @ Vizianagaram RTC Complex",
            incident_type="Cardiac Arrest / 108-ALS Critical",
            address="Vizianagaram RTC Complex / Fort",
            district="Vizianagaram",
            zone="Vizianagaram Town / GGH / Nellimarla",
            lat=18.1124,
            lon=83.3956,
            location_confidence="HIGH",
            timestamp_iso="2026-03-14T17:28:00Z",
            source="AP_SCENARIO",
            base_severity=1.0,
            people_affected=1,
            vulnerable_site=True,
            wait_minutes=2.0,
            escalation_risk=0.95,
            report_count=2,
            fused_texts=["64yo passenger collapsed near Vizianagaram RTC Complex, CPR in progress"],
            required_units={"108-ALS": 1},
            required_capacity=2,
            max_response_min=8.0,
        ),
        Incident(
            id="AP-INC-103",
            title="Warehouse Structure Fire @ NAD Junction",
            incident_type="Structure / Industrial Fire",
            address="NAD Junction",
            district="Visakhapatnam",
            zone="NAD / Airport Corridor",
            lat=17.7455,
            lon=83.2314,
            location_confidence="HIGH",
            timestamp_iso="2026-03-14T17:24:00Z",
            source="AP_SCENARIO",
            base_severity=0.92,
            people_affected=10,
            vulnerable_site=True,
            wait_minutes=6.0,
            escalation_risk=0.90,
            report_count=3,
            fused_texts=["Thick black smoke from godown near NAD Kotha Road flyover"],
            required_units={"AP-Engine": 2, "AP-Ladder": 1, "108-ALS": 1},
            required_capacity=8,
            max_response_min=10.0,
        ),
        Incident(
            id="AP-INC-104",
            title="NH-16 Bus-Truck Collision @ Bhogapuram",
            incident_type="NH-16 / Road Accident",
            address="Bhogapuram (NH-16 Corridor)",
            district="Vizianagaram",
            zone="Bhogapuram / NH-16 Airport Zone",
            lat=18.0279,
            lon=83.4955,
            location_confidence="HIGH",
            timestamp_iso="2026-03-14T17:20:00Z",
            source="AP_SCENARIO",
            base_severity=0.68,
            people_affected=9,
            vulnerable_site=True,
            wait_minutes=11.0,
            escalation_risk=0.65,
            report_count=3,
            fused_texts=["Highway collision on NH-16 near Bhogapuram junction"],
            required_units={"AP-Engine": 1, "108-BLS": 1},
            required_capacity=5,
            max_response_min=14.0,
        ),
        Incident(
            id="AP-INC-105",
            title="Student Sports Injury / Aid @ Raghu Engineering College (Dakamarri)",
            incident_type="108-BLS Aid Response",
            address="Raghu Engineering College (Dakamarri)",
            district="Visakhapatnam",
            zone="Dakamarri / Tagarapuvalasa / Bheemili",
            lat=17.9682,
            lon=83.4126,
            location_confidence="HIGH",
            timestamp_iso="2026-03-14T17:14:00Z",
            source="AP_SCENARIO",
            base_severity=0.36,
            people_affected=1,
            vulnerable_site=True,
            wait_minutes=17.0,
            escalation_risk=0.25,
            report_count=1,
            fused_texts=["Suspected fracture on campus ground, patient conscious"],
            required_units={"108-BLS": 1},
            required_capacity=2,
            max_response_min=18.0,
        ),
        Incident(
            id="AP-INC-106",
            title="Residential Gas Cylinder Alert @ Kothavalasa",
            incident_type="108-ALS Medical Emergency",
            address="Kothavalasa",
            district="Vizianagaram",
            zone="Kothavalasa / S.Kota Corridor",
            lat=17.8907,
            lon=83.1922,
            location_confidence="HIGH",
            timestamp_iso="2026-03-14T17:22:00Z",
            source="AP_SCENARIO",
            base_severity=0.80,
            people_affected=3,
            vulnerable_site=False,
            wait_minutes=8.0,
            escalation_risk=0.72,
            report_count=2,
            fused_texts=["Smoke inhalation inside home near Kothavalasa railway gate"],
            required_units={"108-ALS": 1},
            required_capacity=3,
            max_response_min=14.0,
        ),
    ]
    return incidents, fleet, "6 concurrent Visakhapatnam & Vizianagaram emergencies across NH-16, Industrial, and District hubs."


def parse_uploaded_csv_or_json(filename: str, content: bytes) -> Tuple[List[Incident], List[ResourceUnit]]:
    """Parse user-uploaded CSV or JSON dataset of incidents (and optional resources) for Req 01."""
    text = content.decode("utf-8", errors="replace")
    incidents: List[Incident] = []
    resources: List[ResourceUnit] = []

    rows: List[Dict] = []
    if filename.lower().endswith(".json"):
        data = json.loads(text)
        if isinstance(data, dict):
            rows = data.get("incidents", [])
            for idx, r in enumerate(data.get("resources", [])):
                zone, dist = assign_ap_zone(float(r["lat"]), float(r["lon"]))
                resources.append(
                    ResourceUnit(
                        id=str(r.get("id", f"UPL-U-{idx+1}")),
                        callsign=str(r.get("callsign", f"Unit-{idx+1}")),
                        unit_type=r["unit_type"],
                        station_id=str(r.get("station_id", "ST-CUSTOM")),
                        station_name=str(r.get("station_name", "Uploaded Station")),
                        district=dist,  # type: ignore[arg-type]
                        zone=zone,
                        lat=float(r["lat"]),
                        lon=float(r["lon"]),
                        capacity=int(r.get("capacity", 4)),
                        max_travel_km=float(r.get("max_travel_km", 25.0)),
                        status=r.get("status", "AVAILABLE"),
                    )
                )
        elif isinstance(data, list):
            rows = data
    else:
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)

    for idx, row in enumerate(rows):
        title = str(row.get("title") or row.get("description") or f"Uploaded Incident #{idx+1}")
        loc = str(row.get("address") or row.get("location") or "")
        lat_raw = row.get("lat") or row.get("latitude")
        lon_raw = row.get("lon") or row.get("longitude")
        if lat_raw and lon_raw:
            lat, lon = float(lat_raw), float(lon_raw)
            zone, dist = assign_ap_zone(lat, lon)
            conf = "HIGH"
            matched = loc or f"{lat:.4f}, {lon:.4f}"
        else:
            lat, lon, matched, dist, conf = gazetteer.resolve_location(title, loc)
            zone, dist = assign_ap_zone(lat, lon)

        prof = classify_ap_emergency(title, str(row.get("incident_type", "")))
        people = max(1, int(float(row.get("people_affected", 1) or 1)))
        wait_m = max(0.0, float(row.get("wait_minutes", 2.0) or 2.0))
        vuln = str(row.get("vulnerable_site", "false")).lower() in ("true", "1", "yes")
        reps = max(1, int(float(row.get("report_count", 1) or 1)))

        incidents.append(
            Incident(
                id=str(row.get("id") or f"CSV-{idx+1:03d}"),
                title=title,
                incident_type=prof["canonical_type"],
                address=matched,
                district=dist,  # type: ignore[arg-type]
                zone=zone,
                lat=lat,
                lon=lon,
                location_confidence=conf,  # type: ignore[arg-type]
                timestamp_iso=str(row.get("timestamp_iso") or "2026-03-14T17:30:00Z"),
                source="CSV_UPLOAD",
                base_severity=prof["base_severity"],
                people_affected=people,
                vulnerable_site=vuln,
                wait_minutes=wait_m,
                escalation_risk=prof["escalation_risk"],
                report_count=reps,
                fused_texts=[title],
                required_units=dict(prof["required_units"]),
                required_capacity=max(prof["required_capacity"], min(8, people)),
                max_response_min=prof["max_response_min"],
            )
        )

    return incidents, resources
