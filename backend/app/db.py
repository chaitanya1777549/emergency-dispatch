from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    delete,
    select,
)
from sqlalchemy.engine import Engine

from .models import (
    AuditLogEntry,
    DispatchPlan,
    Incident,
    ResourceUnit,
    UrgencyWeights,
)

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")

metadata = MetaData()

app_meta_table = Table(
    "ap_app_meta",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("scenario_id", String(100), nullable=False),
    Column("scenario_note", Text, nullable=False, default=""),
    Column("solver_mode", String(20), nullable=False, default="CPSAT"),
    Column("plan_version", Integer, nullable=False, default=1),
    Column("weights_json", JSON, nullable=False),
    Column("current_plan_json", JSON, nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

incidents_table = Table(
    "ap_incidents",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("title", Text, nullable=False),
    Column("incident_type", String(120), nullable=False),
    Column("address", Text, nullable=False),
    Column("district", String(40), nullable=False),
    Column("zone", String(120), nullable=False),
    Column("lat", Float, nullable=False),
    Column("lon", Float, nullable=False),
    Column("location_confidence", String(32), nullable=False),
    Column("timestamp_iso", String(64), nullable=False),
    Column("source", String(32), nullable=False),
    Column("base_severity", Float, nullable=False),
    Column("people_affected", Integer, nullable=False),
    Column("vulnerable_site", Boolean, nullable=False),
    Column("wait_minutes", Float, nullable=False),
    Column("escalation_risk", Float, nullable=False),
    Column("report_count", Integer, nullable=False),
    Column("status", String(24), nullable=False),
    Column("urgency_score", Float, nullable=False),
    Column("urgency_rank", Integer, nullable=False),
    Column("rank_delta", Integer, nullable=False, default=0),
    Column("required_capacity", Integer, nullable=False),
    Column("max_response_min", Float, nullable=False),
    Column("fused_texts_json", JSON, nullable=False),
    Column("fused_reports_json", JSON, nullable=False),
    Column("required_units_json", JSON, nullable=False),
    Column("factor_breakdown_json", JSON, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

resources_table = Table(
    "ap_resources",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("callsign", String(64), nullable=False),
    Column("unit_type", String(32), nullable=False),
    Column("station_id", String(64), nullable=False),
    Column("station_name", Text, nullable=False),
    Column("district", String(40), nullable=False),
    Column("zone", String(120), nullable=False),
    Column("lat", Float, nullable=False),
    Column("lon", Float, nullable=False),
    Column("capacity", Integer, nullable=False),
    Column("max_travel_km", Float, nullable=False),
    Column("status", String(24), nullable=False),
    Column("unavailable_reason", Text, nullable=True),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

active_missions_table = Table(
    "ap_active_missions",
    metadata,
    Column("allocation_id", String(128), primary_key=True),
    Column("incident_id", String(64), nullable=False),
    Column("incident_title", Text, nullable=False),
    Column("unit_id", String(64), nullable=False),
    Column("unit_callsign", String(64), nullable=False),
    Column("unit_type", String(32), nullable=False),
    Column("station_name", Text, nullable=False),
    Column("distance_km", Float, nullable=False),
    Column("eta_min", Float, nullable=False),
    Column("urgency_score", Float, nullable=False),
    Column("urgency_rank", Integer, nullable=False),
    Column("approval_status", String(32), nullable=False),
    Column("approved_by", String(80), nullable=True),
    Column("human_note", Text, nullable=True),
    Column("dispatched_at", String(64), nullable=True),
    Column("payload_json", JSON, nullable=False),
)

audit_log_table = Table(
    "ap_audit_log",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("timestamp", String(64), nullable=False),
    Column("plan_version", Integer, nullable=False),
    Column("action", String(64), nullable=False),
    Column("incident_id", String(64), nullable=True),
    Column("unit_id", String(64), nullable=True),
    Column("previous_unit_id", String(64), nullable=True),
    Column("dispatcher_name", String(80), nullable=False),
    Column("note", Text, nullable=True),
)


class DatabaseStore:
    """PostgreSQL (Supabase) / SQLAlchemy state store for AP-108 emergency dispatch."""

    def __init__(self, database_url: Optional[str] = None, force_enable: bool = False) -> None:
        self.engine: Optional[Engine] = None
        self.is_connected: bool = False
        self.last_error: Optional[str] = None

        if not force_enable and (
            "pytest" in sys.modules or os.getenv("DISABLE_DB_PERSISTENCE", "").strip() == "1"
        ):
            return

        raw_url = (database_url if database_url is not None else os.getenv("DATABASE_URL", "")).strip()
        if not raw_url:
            return

        if raw_url.startswith("postgres://"):
            raw_url = "postgresql://" + raw_url[len("postgres://") :]

        is_postgres = raw_url.startswith("postgresql")
        if is_postgres and "sslmode=" not in raw_url and "supabase" in raw_url:
            sep = "&" if "?" in raw_url else "?"
            raw_url = f"{raw_url}{sep}sslmode=require"

        try:
            engine_kwargs: Dict[str, Any] = {"future": True}
            if is_postgres:
                engine_kwargs.update(
                    {
                        "pool_pre_ping": True,
                        "pool_size": 3,
                        "max_overflow": 2,
                        "pool_recycle": 300,
                        "connect_args": {"connect_timeout": 8},
                    }
                )
            self.engine = create_engine(raw_url, **engine_kwargs)
            metadata.create_all(self.engine)
            self.is_connected = True
            self.last_error = None
        except Exception as exc:
            self.engine = None
            self.is_connected = False
            self.last_error = f"{type(exc).__name__}: {exc}"

    def load_state(self) -> Optional[Dict[str, Any]]:
        if not self.engine or not self.is_connected:
            return None
        try:
            with self.engine.connect() as conn:
                meta_row = conn.execute(
                    select(app_meta_table).where(app_meta_table.c.id == 1)
                ).mappings().first()
                if not meta_row:
                    return None

                inc_rows = conn.execute(select(incidents_table)).mappings().all()
                res_rows = conn.execute(select(resources_table)).mappings().all()
                if not res_rows:
                    return None

                mission_rows = conn.execute(select(active_missions_table)).mappings().all()
                audit_rows = conn.execute(
                    select(audit_log_table).order_by(audit_log_table.c.id.asc())
                ).mappings().all()

                incidents: List[Incident] = []
                for row in inc_rows:
                    incidents.append(
                        Incident(
                            id=row["id"],
                            title=row["title"],
                            incident_type=row["incident_type"],
                            address=row["address"],
                            district=row["district"],
                            zone=row["zone"],
                            lat=row["lat"],
                            lon=row["lon"],
                            location_confidence=row["location_confidence"],
                            timestamp_iso=row["timestamp_iso"],
                            source=row["source"],
                            base_severity=row["base_severity"],
                            people_affected=row["people_affected"],
                            vulnerable_site=row["vulnerable_site"],
                            wait_minutes=row["wait_minutes"],
                            escalation_risk=row["escalation_risk"],
                            report_count=row["report_count"],
                            fused_texts=row["fused_texts_json"] or [],
                            fused_reports=row["fused_reports_json"] or [],
                            required_units=row["required_units_json"] or {},
                            required_capacity=row["required_capacity"],
                            max_response_min=row["max_response_min"],
                            status=row["status"],
                            urgency_score=row["urgency_score"],
                            urgency_rank=row["urgency_rank"],
                            rank_delta=row["rank_delta"],
                            factor_breakdown=row["factor_breakdown_json"] or {},
                        )
                    )
                incidents.sort(key=lambda x: (x.urgency_rank, x.id))

                resources = [
                    ResourceUnit(
                        id=r["id"],
                        callsign=r["callsign"],
                        unit_type=r["unit_type"],
                        station_id=r["station_id"],
                        station_name=r["station_name"],
                        district=r["district"],
                        zone=r["zone"],
                        lat=r["lat"],
                        lon=r["lon"],
                        capacity=r["capacity"],
                        max_travel_km=r["max_travel_km"],
                        status=r["status"],
                        unavailable_reason=r["unavailable_reason"],
                    )
                    for r in res_rows
                ]
                resources.sort(key=lambda u: u.id)

                active_missions = [dict(m["payload_json"]) for m in mission_rows]
                audit_log = [
                    AuditLogEntry(
                        timestamp=a["timestamp"],
                        plan_version=a["plan_version"],
                        action=a["action"],
                        incident_id=a["incident_id"],
                        unit_id=a["unit_id"],
                        previous_unit_id=a["previous_unit_id"],
                        dispatcher_name=a["dispatcher_name"],
                        note=a["note"],
                    )
                    for a in audit_rows[-80:]
                ]
                current_plan = (
                    DispatchPlan(**meta_row["current_plan_json"])
                    if meta_row["current_plan_json"]
                    else None
                )

                return {
                    "scenario_id": meta_row["scenario_id"],
                    "scenario_note": meta_row["scenario_note"],
                    "solver_mode": meta_row["solver_mode"],
                    "plan_version": meta_row["plan_version"],
                    "weights": UrgencyWeights(**meta_row["weights_json"]),
                    "current_plan": current_plan,
                    "incidents": incidents,
                    "resources": resources,
                    "active_missions": active_missions,
                    "audit_log": audit_log,
                }
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

    def save_state(
        self,
        *,
        scenario_id: str,
        scenario_note: str,
        solver_mode: str,
        plan_version: int,
        weights: UrgencyWeights,
        current_plan: Optional[DispatchPlan],
        incidents: List[Incident],
        resources: List[ResourceUnit],
        active_missions: List[Dict[str, Any]],
        audit_log: List[AuditLogEntry],
    ) -> bool:
        if not self.engine or not self.is_connected:
            return False

        now = datetime.now(timezone.utc)
        try:
            with self.engine.begin() as conn:
                conn.execute(delete(app_meta_table))
                conn.execute(
                    app_meta_table.insert().values(
                        id=1,
                        scenario_id=scenario_id,
                        scenario_note=scenario_note,
                        solver_mode=solver_mode,
                        plan_version=plan_version,
                        weights_json=weights.model_dump(),
                        current_plan_json=current_plan.model_dump() if current_plan else None,
                        updated_at=now,
                    )
                )

                conn.execute(delete(incidents_table))
                if incidents:
                    conn.execute(
                        incidents_table.insert(),
                        [
                            {
                                "id": inc.id,
                                "title": inc.title,
                                "incident_type": inc.incident_type,
                                "address": inc.address,
                                "district": inc.district,
                                "zone": inc.zone,
                                "lat": inc.lat,
                                "lon": inc.lon,
                                "location_confidence": inc.location_confidence,
                                "timestamp_iso": inc.timestamp_iso,
                                "source": inc.source,
                                "base_severity": inc.base_severity,
                                "people_affected": inc.people_affected,
                                "vulnerable_site": inc.vulnerable_site,
                                "wait_minutes": inc.wait_minutes,
                                "escalation_risk": inc.escalation_risk,
                                "report_count": inc.report_count,
                                "status": inc.status,
                                "urgency_score": inc.urgency_score,
                                "urgency_rank": inc.urgency_rank,
                                "rank_delta": inc.rank_delta,
                                "required_capacity": inc.required_capacity,
                                "max_response_min": inc.max_response_min,
                                "fused_texts_json": inc.fused_texts,
                                "fused_reports_json": [fr.model_dump() for fr in inc.fused_reports],
                                "required_units_json": inc.required_units,
                                "factor_breakdown_json": inc.factor_breakdown,
                                "updated_at": now,
                            }
                            for inc in incidents
                        ],
                    )

                conn.execute(delete(resources_table))
                if resources:
                    conn.execute(
                        resources_table.insert(),
                        [
                            {
                                "id": r.id,
                                "callsign": r.callsign,
                                "unit_type": r.unit_type,
                                "station_id": r.station_id,
                                "station_name": r.station_name,
                                "district": r.district,
                                "zone": r.zone,
                                "lat": r.lat,
                                "lon": r.lon,
                                "capacity": r.capacity,
                                "max_travel_km": r.max_travel_km,
                                "status": r.status,
                                "unavailable_reason": r.unavailable_reason,
                                "updated_at": now,
                            }
                            for r in resources
                        ],
                    )

                conn.execute(delete(active_missions_table))
                if active_missions:
                    conn.execute(
                        active_missions_table.insert(),
                        [
                            {
                                "allocation_id": str(m["allocation_id"]),
                                "incident_id": str(m["incident_id"]),
                                "incident_title": str(m["incident_title"]),
                                "unit_id": str(m["unit_id"]),
                                "unit_callsign": str(m["unit_callsign"]),
                                "unit_type": str(m["unit_type"]),
                                "station_name": str(m["station_name"]),
                                "distance_km": float(m["distance_km"]),
                                "eta_min": float(m["eta_min"]),
                                "urgency_score": float(m["urgency_score"]),
                                "urgency_rank": int(m["urgency_rank"]),
                                "approval_status": str(m.get("approval_status", "APPROVED")),
                                "approved_by": m.get("approved_by"),
                                "human_note": m.get("human_note"),
                                "dispatched_at": m.get("dispatched_at"),
                                "payload_json": m,
                            }
                            for m in active_missions
                        ],
                    )

                conn.execute(delete(audit_log_table))
                recent_audit = audit_log[-80:]
                if recent_audit:
                    conn.execute(
                        audit_log_table.insert(),
                        [
                            {
                                "timestamp": a.timestamp,
                                "plan_version": a.plan_version,
                                "action": a.action,
                                "incident_id": a.incident_id,
                                "unit_id": a.unit_id,
                                "previous_unit_id": a.previous_unit_id,
                                "dispatcher_name": a.dispatcher_name,
                                "note": a.note,
                            }
                            for a in recent_audit
                        ],
                    )
            self.last_error = None
            return True
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return False


db_store = DatabaseStore()
