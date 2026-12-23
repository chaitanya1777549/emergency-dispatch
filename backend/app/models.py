from __future__ import annotations

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


UnitType = Literal["108-ALS", "108-BLS", "AP-Engine", "AP-Ladder", "APSDMA-Hazmat"]
IncidentStatus = Literal["OPEN", "DISPATCHED", "RESOLVED"]
UnitStatus = Literal["AVAILABLE", "DISPATCHED", "UNAVAILABLE"]
ApprovalStatus = Literal["PENDING_HUMAN", "APPROVED", "OVERRIDDEN", "HELD"]
ChangeType = Literal[
    "ADDED",
    "UNIT_CHANGED",
    "REMOVED",
    "UNMET_ALERT",
    "RELOCATED",
    "RANK_SHIFT",
]


class WeightFactorDoc(BaseModel):
    key: str
    label: str
    default_weight: float
    min_value: float = 0.0
    max_value: float = 1.0
    description: str
    formula_note: str


WEIGHT_DOCUMENTATION: List[WeightFactorDoc] = [
    WeightFactorDoc(
        key="severity",
        label="Clinical / Hazard Severity",
        default_weight=0.35,
        description="Immediate life or structural threat based on emergency category and triage extraction.",
        formula_note="Normalized [0, 1]: Cardiac/Rescue=1.0, Structure/Industrial Fire=0.92, Hazmat=0.90, NH-16 Crash=0.68, Aid=0.36.",
    ),
    WeightFactorDoc(
        key="life_safety",
        label="People at Risk & Vulnerable Sites",
        default_weight=0.25,
        description="Captures estimated casualties/people exposed and proximity to schools, colleges, hospitals, or NH-16.",
        formula_note="min(1.0, people_affected / 25.0) * 0.7 + (0.3 if vulnerable_site else 0.0).",
    ),
    WeightFactorDoc(
        key="wait_time",
        label="Elapsed Wait Time Escalation",
        default_weight=0.20,
        description="Prevents lower-severity rural/suburban calls from starving as waiting minutes grow.",
        formula_note="min(1.0, wait_minutes / 20.0), saturating at 20 minutes waiting.",
    ),
    WeightFactorDoc(
        key="escalation",
        label="Dynamic Escalation & Spread Risk",
        default_weight=0.10,
        description="Likelihood that delay causes secondary harm (e.g., chemical leak drift, fire spread, highway pileup).",
        formula_note="Assessed escalation index [0.0 to 1.0] extracted from caller narrative & hazard class.",
    ),
    WeightFactorDoc(
        key="corroboration",
        label="Multi-Caller Corroboration",
        default_weight=0.10,
        description="Boosts confidence when multiple independent callers/recordings confirm the same emergency.",
        formula_note="min(1.0, (report_count - 1) / 4.0); 1 report = 0.0, 5+ fused reports = 1.0.",
    ),
]


class UrgencyWeights(BaseModel):
    severity: float = Field(0.35, ge=0.0, le=1.0)
    life_safety: float = Field(0.25, ge=0.0, le=1.0)
    wait_time: float = Field(0.20, ge=0.0, le=1.0)
    escalation: float = Field(0.10, ge=0.0, le=1.0)
    corroboration: float = Field(0.10, ge=0.0, le=1.0)

    def normalized(self) -> Dict[str, float]:
        total = (
            self.severity
            + self.life_safety
            + self.wait_time
            + self.escalation
            + self.corroboration
        )
        if total <= 1e-9:
            return {
                "severity": 0.35,
                "life_safety": 0.25,
                "wait_time": 0.20,
                "escalation": 0.10,
                "corroboration": 0.10,
            }
        return {
            "severity": round(self.severity / total, 4),
            "life_safety": round(self.life_safety / total, 4),
            "wait_time": round(self.wait_time / total, 4),
            "escalation": round(self.escalation / total, 4),
            "corroboration": round(self.corroboration / total, 4),
        }


class RawCallerReport(BaseModel):
    report_id: str
    caller_text: str
    incident_type_hint: Optional[str] = None
    location_phrase: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    timestamp_iso: str
    people_affected: int = 1
    vulnerable_site: bool = False
    escalation_risk: float = 0.35
    audio_filename: Optional[str] = None
    audio_url: Optional[str] = None
    source_channel: Literal["AUDIO_WHISPER", "LIVE_MIC", "MOBILE_SOS", "TEXT_FORM", "CSV_UPLOAD", "SCENARIO"] = "TEXT_FORM"
    device_id: Optional[str] = None


class FusedReportDetail(BaseModel):
    report_id: str
    caller_text: str
    extracted_location: str
    audio_filename: Optional[str] = None
    audio_url: Optional[str] = None
    source_channel: str
    timestamp_iso: str


class PipelineStepTiming(BaseModel):
    step: str
    engine: str
    duration_ms: float
    status: Literal["OK", "FALLBACK", "PAUSED_FOR_HUMAN"] = "OK"
    detail: str


class Incident(BaseModel):
    id: str
    title: str
    incident_type: str
    address: str
    district: Literal["Visakhapatnam", "Vizianagaram"] = "Visakhapatnam"
    zone: str
    lat: float
    lon: float
    location_confidence: Literal["HIGH", "MEDIUM", "LOW_NEEDS_REVIEW"] = "HIGH"
    timestamp_iso: str
    source: Literal["AP_SCENARIO", "AUDIO_FUSED", "TEXT_INTAKE", "CSV_UPLOAD"] = "AP_SCENARIO"
    base_severity: float = Field(..., ge=0.0, le=1.0)
    people_affected: int = Field(1, ge=1)
    vulnerable_site: bool = False
    vulnerable_reason: Optional[str] = None
    wait_minutes: float = Field(0.0, ge=0.0)
    escalation_risk: float = Field(0.3, ge=0.0, le=1.0)
    report_count: int = Field(1, ge=1)
    fused_texts: List[str] = Field(default_factory=list)
    fused_reports: List[FusedReportDetail] = Field(default_factory=list)
    required_units: Dict[UnitType, int]
    required_capacity: int = Field(2, ge=1)
    max_response_min: float = Field(12.0, gt=0.0)
    status: IncidentStatus = "OPEN"
    urgency_score: float = 0.0
    urgency_rank: int = 1
    rank_delta: int = 0
    factor_breakdown: Dict[str, float] = Field(default_factory=dict)


class ResourceUnit(BaseModel):
    id: str
    callsign: str
    unit_type: UnitType
    station_id: str
    station_name: str
    district: Literal["Visakhapatnam", "Vizianagaram"]
    zone: str
    lat: float
    lon: float
    capacity: int = Field(4, ge=1)
    max_travel_km: float = Field(25.0, gt=0.0)
    status: UnitStatus = "AVAILABLE"
    unavailable_reason: Optional[str] = None


class AllocationRecommendation(BaseModel):
    allocation_id: str
    incident_id: str
    incident_title: str
    unit_id: str
    unit_callsign: str
    unit_type: UnitType
    station_name: str
    distance_km: float
    eta_min: float
    route_coords: List[List[float]] = Field(default_factory=list)
    urgency_score: float
    urgency_rank: int
    reasons: List[str]
    alternatives_considered: List[str]
    coverage_impact_note: str
    approval_status: ApprovalStatus = "PENDING_HUMAN"
    approved_by: Optional[str] = None
    human_note: Optional[str] = None


class StandbyRelocation(BaseModel):
    unit_id: str
    unit_callsign: str
    unit_type: UnitType
    from_station: str
    to_station: str
    to_zone: str
    distance_km: float
    eta_min: float
    route_coords: List[List[float]] = Field(default_factory=list)
    reason: str


class UnmetIncident(BaseModel):
    incident_id: str
    incident_title: str
    missing_units: Dict[str, int]
    reason: str


class PlanChangeItem(BaseModel):
    change_type: ChangeType
    incident_id: Optional[str] = None
    unit_id: Optional[str] = None
    summary: str
    details: str


class ZoneCoverageStatus(BaseModel):
    zone: str
    district: Literal["Visakhapatnam", "Vizianagaram"]
    demand_weight: float
    center_lat: float
    center_lon: float
    covering_units_within_target: int
    is_covered: bool


class DispatchPlan(BaseModel):
    plan_version: int
    generated_at: str
    solver_mode: Literal["CPSAT", "GREEDY"]
    solve_time_ms: float
    total_pipeline_ms: float = 0.0
    langgraph_thread_id: str = "ap-dispatch-main"
    pipeline_trace: List[PipelineStepTiming] = Field(default_factory=list)
    weights_used: Dict[str, float]
    allocations: List[AllocationRecommendation]
    relocations: List[StandbyRelocation]
    unmet_incidents: List[UnmetIncident]
    zone_coverage: List[ZoneCoverageStatus]
    coverage_score: float
    avg_eta_min: float
    p1_avg_eta_min: float
    diff_from_previous: List[PlanChangeItem] = Field(default_factory=list)
    human_gate_notice: str = (
        "RECOMMENDATION ONLY — LangGraph paused at Human Dispatcher Checkpoint. Review & approve before real deployment."
    )


class AuditLogEntry(BaseModel):
    timestamp: str
    plan_version: int
    action: str
    incident_id: Optional[str] = None
    unit_id: Optional[str] = None
    previous_unit_id: Optional[str] = None
    dispatcher_name: str
    note: Optional[str] = None


class AddIncidentRequest(BaseModel):
    title: str
    incident_type: str = "Cardiac Arrest / Medic Critical"
    address: str = "Madhurawada (NH-16)"
    lat: Optional[float] = None
    lon: Optional[float] = None
    people_affected: int = Field(2, ge=1)
    vulnerable_site: bool = False
    wait_minutes: float = Field(0.0, ge=0.0)
    escalation_risk: float = Field(0.7, ge=0.0, le=1.0)
    report_count: int = Field(1, ge=1)
    required_units: Optional[Dict[UnitType, int]] = None
    required_capacity: Optional[int] = None
    max_response_min: Optional[float] = None


class ToggleResourceRequest(BaseModel):
    status: UnitStatus
    reason: Optional[str] = None


class HumanDecisionRequest(BaseModel):
    decision: Literal["APPROVE", "OVERRIDE", "HOLD"]
    dispatcher_name: str = "AP-108-Commander"
    override_unit_id: Optional[str] = None
    note: Optional[str] = None
