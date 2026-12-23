export type UnitType = '108-ALS' | '108-BLS' | 'AP-Engine' | 'AP-Ladder' | 'APSDMA-Hazmat';
export type UnitStatus = 'AVAILABLE' | 'DISPATCHED' | 'UNAVAILABLE';
export type ApprovalStatus = 'PENDING_HUMAN' | 'APPROVED' | 'OVERRIDDEN' | 'HELD';
export type ChangeType =
  | 'ADDED'
  | 'UNIT_CHANGED'
  | 'REMOVED'
  | 'UNMET_ALERT'
  | 'RELOCATED'
  | 'RANK_SHIFT';

export interface WeightFactorDoc {
  key: string;
  label: string;
  default_weight: number;
  min_value: number;
  max_value: number;
  description: string;
  formula_note: string;
}

export interface UrgencyWeights {
  severity: number;
  life_safety: number;
  wait_time: number;
  escalation: number;
  corroboration: number;
}

export interface FusedReportDetail {
  report_id: string;
  caller_text: string;
  extracted_location: string;
  audio_filename: string | null;
  audio_url: string | null;
  source_channel: string;
  timestamp_iso: string;
}

export interface PipelineStepTiming {
  step: string;
  engine: string;
  duration_ms: number;
  status: 'OK' | 'FALLBACK' | 'PAUSED_FOR_HUMAN';
  detail: string;
}

export interface Incident {
  id: string;
  title: string;
  incident_type: string;
  address: string;
  district: 'Visakhapatnam' | 'Vizianagaram';
  zone: string;
  lat: number;
  lon: number;
  location_confidence: 'HIGH' | 'MEDIUM' | 'LOW_NEEDS_REVIEW';
  timestamp_iso: string;
  source: string;
  base_severity: number;
  people_affected: number;
  vulnerable_site: boolean;
  vulnerable_reason?: string | null;
  wait_minutes: number;
  escalation_risk: number;
  report_count: number;
  fused_texts: string[];
  fused_reports: FusedReportDetail[];
  required_units: Record<string, number>;
  required_capacity: number;
  max_response_min: number;
  status: 'OPEN' | 'DISPATCHED' | 'RESOLVED';
  urgency_score: number;
  urgency_rank: number;
  rank_delta: number;
  factor_breakdown: Record<string, number>;
}

export interface ResourceUnit {
  id: string;
  callsign: string;
  unit_type: UnitType;
  station_id: string;
  station_name: string;
  district: 'Visakhapatnam' | 'Vizianagaram';
  zone: string;
  lat: number;
  lon: number;
  capacity: number;
  max_travel_km: number;
  status: UnitStatus;
  unavailable_reason: string | null;
}

export interface AllocationRecommendation {
  allocation_id: string;
  incident_id: string;
  incident_title: string;
  unit_id: string;
  unit_callsign: string;
  unit_type: UnitType;
  station_name: string;
  distance_km: number;
  eta_min: number;
  route_coords: [number, number][];
  urgency_score: number;
  urgency_rank: number;
  reasons: string[];
  alternatives_considered: string[];
  coverage_impact_note: string;
  approval_status: ApprovalStatus;
  approved_by: string | null;
  human_note: string | null;
}

export interface StandbyRelocation {
  unit_id: string;
  unit_callsign: string;
  unit_type: UnitType;
  from_station: string;
  to_station: string;
  to_zone: string;
  distance_km: number;
  eta_min: number;
  route_coords: [number, number][];
  reason: string;
}

export interface UnmetIncident {
  incident_id: string;
  incident_title: string;
  missing_units: Record<string, number>;
  reason: string;
}

export interface PlanChangeItem {
  change_type: ChangeType;
  incident_id: string | null;
  unit_id: string | null;
  summary: string;
  details: string;
}

export interface ZoneCoverageStatus {
  zone: string;
  district: 'Visakhapatnam' | 'Vizianagaram';
  demand_weight: number;
  center_lat: number;
  center_lon: number;
  covering_units_within_target: number;
  is_covered: boolean;
}

export interface DispatchPlan {
  plan_version: number;
  generated_at: string;
  solver_mode: 'CPSAT' | 'GREEDY';
  solve_time_ms: number;
  total_pipeline_ms: number;
  langgraph_thread_id: string;
  pipeline_trace: PipelineStepTiming[];
  weights_used: Record<string, number>;
  allocations: AllocationRecommendation[];
  relocations: StandbyRelocation[];
  unmet_incidents: UnmetIncident[];
  zone_coverage: ZoneCoverageStatus[];
  coverage_score: number;
  avg_eta_min: number;
  p1_avg_eta_min: number;
  diff_from_previous: PlanChangeItem[];
  human_gate_notice: string;
}

export interface AuditLogEntry {
  timestamp: string;
  plan_version: number;
  action: string;
  incident_id: string | null;
  unit_id: string | null;
  previous_unit_id: string | null;
  dispatcher_name: string;
  note: string | null;
}

export interface AppStateResponse {
  region: string;
  scenario_id: string;
  scenario_note: string;
  solver_mode: 'CPSAT' | 'GREEDY';
  using_osm_graph: boolean;
  osm_nodes: number;
  gazetteer_places: number;
  groq_configured: boolean;
  gemini_configured: boolean;
  postgres_configured?: boolean;
  storage_backend?: string;
  weights: UrgencyWeights;
  normalized_weights: Record<string, number>;
  weight_docs: WeightFactorDoc[];
  incidents: Incident[];
  resources: ResourceUnit[];
  plan: DispatchPlan;
  active_missions?: AllocationRecommendation[];
  intake_receipt?: {
    report_id: string | null;
    transcript: string;
    incident_id: string | null;
    incident_title: string | null;
    vulnerable_reason?: string | null;
  };
  tracking?: SosTrackResponse;
  greedy_comparison: {
    coverage_score: number;
    avg_eta_min: number;
    p1_avg_eta_min: number;
    unmet_count: number;
    solve_time_ms: number;
  } | null;
  audit_log: AuditLogEntry[];
}

export interface CommanderUser {
  email: string;
  name: string;
  role: string;
  officer_title?: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: CommanderUser;
}

export interface SosTrackUnit {
  unit_callsign: string;
  unit_type: string;
  station_name?: string;
  eta_min: number;
  approval_status: string;
}

export interface SosTrackResponse {
  incident_id: string;
  title: string;
  zone: string;
  status: string;
  vulnerable_reason?: string | null;
  stage: 'RESOLVED' | 'DISPATCHED' | 'AWAITING_COMMANDER' | 'QUEUED';
  assigned_units: SosTrackUnit[];
}

export interface ScenarioMeta {
  id: string;
  name: string;
  description: string;
}
