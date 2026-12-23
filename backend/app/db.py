from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
    update,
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

security_codes_table = Table(
    "ap_security_codes",
    metadata,
    Column("code", String(64), primary_key=True),
    Column("officer_title", String(120), nullable=False),
    Column("district", String(80), nullable=False),
    Column("is_active", Boolean, nullable=False, default=True),
    Column("used_count", Integer, nullable=False, default=0),
    Column("last_used_by", String(160), nullable=True),
    Column("last_used_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

commanders_table = Table(
    "ap_commanders",
    metadata,
    Column("email", String(160), primary_key=True),
    Column("name", String(120), nullable=False),
    Column("role", String(40), nullable=False, default="COMMANDER"),
    Column("password_salt", String(128), nullable=False),
    Column("password_hash", String(128), nullable=False),
    Column("security_code", String(64), nullable=False),
    Column("is_active", Boolean, nullable=False, default=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

DEFAULT_SECURITY_CODES = [
    {
        "code": "AP108-VSP-901",
        "officer_title": "Visakhapatnam District Nodal Officer",
        "district": "Visakhapatnam",
    },
    {
        "code": "AP108-VZM-902",
        "officer_title": "Vizianagaram District Nodal Officer",
        "district": "Vizianagaram",
    },
    {
        "code": "AP108-EOC-903",
        "officer_title": "AP State EOC Operations Commander",
        "district": "Visakhapatnam & Vizianagaram",
    },
]


def _hash_password(password: str, salt_hex: Optional[str] = None) -> Tuple[str, str]:
    salt = salt_hex or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 100_000)
    return salt, digest.hex()


def _verify_password(password: str, salt_hex: str, expected_hash_hex: str) -> bool:
    _, candidate = _hash_password(password, salt_hex)
    return hmac.compare_digest(candidate.encode("utf-8"), expected_hash_hex.encode("utf-8"))


class DatabaseStore:
    """PostgreSQL (Supabase) / SQLAlchemy state & auth store for Rakshak-108."""

    def __init__(self, database_url: Optional[str] = None, force_enable: bool = False) -> None:
        self.engine: Optional[Engine] = None
        self.is_connected: bool = False
        self.last_error: Optional[str] = None
        self._mem_codes: Dict[str, Dict[str, Any]] = {}
        self._mem_users: Dict[str, Dict[str, Any]] = {}
        self._init_memory_auth_defaults()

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
            self.seed_auth_defaults()
        except Exception as exc:
            self.engine = None
            self.is_connected = False
            self.last_error = f"{type(exc).__name__}: {exc}"

    def _init_memory_auth_defaults(self) -> None:
        now = datetime.now(timezone.utc)
        for item in DEFAULT_SECURITY_CODES:
            self._mem_codes[item["code"]] = {
                "code": item["code"],
                "officer_title": item["officer_title"],
                "district": item["district"],
                "is_active": True,
                "used_count": 0,
                "last_used_by": None,
                "last_used_at": None,
                "created_at": now,
            }
        default_email = os.getenv("COMMANDER_EMAIL", "commander@gmail.com").strip().lower()
        default_pass = os.getenv("COMMANDER_PASSWORD", "commander123")
        default_name = os.getenv("COMMANDER_NAME", "Commander-01").strip() or "Commander-01"
        salt, pw_hash = _hash_password(default_pass)
        self._mem_users[default_email] = {
            "email": default_email,
            "name": default_name,
            "role": "COMMANDER",
            "password_salt": salt,
            "password_hash": pw_hash,
            "security_code": "AP108-EOC-903",
            "is_active": True,
            "created_at": now,
        }

    def seed_auth_defaults(self) -> None:
        if not self.engine or not self.is_connected:
            return
        now = datetime.now(timezone.utc)
        default_email = os.getenv("COMMANDER_EMAIL", "commander@gmail.com").strip().lower()
        default_pass = os.getenv("COMMANDER_PASSWORD", "commander123")
        default_name = os.getenv("COMMANDER_NAME", "Commander-01").strip() or "Commander-01"
        try:
            with self.engine.begin() as conn:
                existing_codes = {
                    row["code"]
                    for row in conn.execute(select(security_codes_table.c.code)).mappings().all()
                }
                for item in DEFAULT_SECURITY_CODES:
                    if item["code"] not in existing_codes:
                        conn.execute(
                            security_codes_table.insert().values(
                                code=item["code"],
                                officer_title=item["officer_title"],
                                district=item["district"],
                                is_active=True,
                                used_count=0,
                                last_used_by=None,
                                last_used_at=None,
                                created_at=now,
                            )
                        )
                existing_user = conn.execute(
                    select(commanders_table.c.email).where(commanders_table.c.email == default_email)
                ).first()
                if not existing_user:
                    salt, pw_hash = _hash_password(default_pass)
                    conn.execute(
                        commanders_table.insert().values(
                            email=default_email,
                            name=default_name,
                            role="COMMANDER",
                            password_salt=salt,
                            password_hash=pw_hash,
                            security_code="AP108-EOC-903",
                            is_active=True,
                            created_at=now,
                        )
                    )
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"

    def list_security_codes(self) -> List[Dict[str, Any]]:
        if self.engine and self.is_connected:
            try:
                with self.engine.connect() as conn:
                    rows = conn.execute(
                        select(security_codes_table).order_by(security_codes_table.c.code.asc())
                    ).mappings().all()
                    return [dict(r) for r in rows]
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
        return sorted(self._mem_codes.values(), key=lambda r: r["code"])

    def verify_commander_login(self, email: str, password: str) -> Optional[Dict[str, str]]:
        norm_email = (email or "").strip().lower()
        if not norm_email or not password:
            return None
        if self.engine and self.is_connected:
            try:
                with self.engine.connect() as conn:
                    row = conn.execute(
                        select(commanders_table).where(commanders_table.c.email == norm_email)
                    ).mappings().first()
                if not row or not row["is_active"]:
                    return None
                if _verify_password(password, row["password_salt"], row["password_hash"]):
                    return {
                        "email": row["email"],
                        "name": row["name"],
                        "role": row["role"],
                    }
                return None
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                return None

        mem = self._mem_users.get(norm_email)
        if not mem or not mem.get("is_active", True):
            return None
        if _verify_password(password, mem["password_salt"], mem["password_hash"]):
            return {"email": mem["email"], "name": mem["name"], "role": mem["role"]}
        return None

    def register_commander(
        self,
        *,
        name: str,
        email: str,
        password: str,
        security_code: str,
    ) -> Tuple[Optional[Dict[str, str]], Optional[str], int]:
        """Validate official security code in DB and create a new commander account."""
        clean_name = (name or "").strip()
        norm_email = (email or "").strip().lower()
        norm_code = (security_code or "").strip().upper()

        if len(clean_name) < 2:
            return None, "Enter your full official name (at least 2 characters).", 400
        if "@" not in norm_email or "." not in norm_email.split("@")[-1]:
            return None, "Enter a valid official email address.", 400
        if len(password or "") < 6:
            return None, "Password must be at least 6 characters long.", 400
        if not norm_code:
            return None, "Official security code is required to register.", 403

        now = datetime.now(timezone.utc)
        if self.engine and self.is_connected:
            try:
                with self.engine.begin() as conn:
                    code_row = conn.execute(
                        select(security_codes_table).where(security_codes_table.c.code == norm_code)
                    ).mappings().first()
                    if not code_row or not code_row["is_active"]:
                        return None, "Invalid or unauthorized official security code.", 403

                    existing = conn.execute(
                        select(commanders_table.c.email).where(commanders_table.c.email == norm_email)
                    ).first()
                    if existing:
                        return None, "An account with this email already exists.", 409

                    salt, pw_hash = _hash_password(password)
                    conn.execute(
                        commanders_table.insert().values(
                            email=norm_email,
                            name=clean_name,
                            role="COMMANDER",
                            password_salt=salt,
                            password_hash=pw_hash,
                            security_code=norm_code,
                            is_active=True,
                            created_at=now,
                        )
                    )
                    conn.execute(
                        update(security_codes_table)
                        .where(security_codes_table.c.code == norm_code)
                        .values(
                            used_count=int(code_row["used_count"] or 0) + 1,
                            last_used_by=norm_email,
                            last_used_at=now,
                        )
                    )
                return {
                    "email": norm_email,
                    "name": clean_name,
                    "role": "COMMANDER",
                    "officer_title": code_row["officer_title"],
                }, None, 200
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                return None, f"Database registration error: {exc}", 500

        # In-memory fallback (used only when DB persistence is disabled in tests)
        mem_code = self._mem_codes.get(norm_code)
        if not mem_code or not mem_code.get("is_active", True):
            return None, "Invalid or unauthorized official security code.", 403
        if norm_email in self._mem_users:
            return None, "An account with this email already exists.", 409
        salt, pw_hash = _hash_password(password)
        self._mem_users[norm_email] = {
            "email": norm_email,
            "name": clean_name,
            "role": "COMMANDER",
            "password_salt": salt,
            "password_hash": pw_hash,
            "security_code": norm_code,
            "is_active": True,
            "created_at": now,
        }
        mem_code["used_count"] = int(mem_code.get("used_count", 0)) + 1
        mem_code["last_used_by"] = norm_email
        mem_code["last_used_at"] = now
        return {
            "email": norm_email,
            "name": clean_name,
            "role": "COMMANDER",
            "officer_title": mem_code["officer_title"],
        }, None, 200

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
