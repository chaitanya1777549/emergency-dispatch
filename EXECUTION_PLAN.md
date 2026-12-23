# PS5 Execution Plan — Multi-Incident Emergency Intelligence & Constraint-Based Resource Allocation System

**Event:** IGNITE 2026 (25-Hour Software Hackathon)  
**Problem Statement:** PS5 (locked; all non-PS5 problem statements removed)  
**Reference Documents:**
* [PS5_Problem_Statement.pdf](file:///c:/Users/chait/Desktop/X-Force/PS5_Problem_Statement.pdf)
* [PS5_Round1_Evaluation_Guide.pdf](file:///c:/Users/chait/Desktop/X-Force/PS5_Round1_Evaluation_Guide.pdf)

---

## 1. Core Functional Requirements (Must-Solve Checklist 01–08)

Every implementation choice directly satisfies all 8 mandatory functional criteria:

| ID | Requirement | Concrete Implementation in Our System |
|---|---|---|
| **01** | **Process multiple incidents and resource records from a sample or simulated dataset** | Load real Seattle Fire 911 surge windows + structured multi-type emergency resource records (`ALS`, `BLS`, `Engine`, `Ladder`, `Hazmat`) with station coordinates, capacities, and availability states. |
| **02** | **Calculate urgency using clearly defined factors** | Deterministic, transparent Urgency Formula combining 5 weighted factors: `base_severity`, `life_safety_risk` (people/vulnerability), `wait_time_escalation`, `duplicate_report_boost`, and `hazard_spread_risk`. |
| **03** | **Allocate resources while respecting availability, capacity and travel-distance constraints** | `OR-Tools CP-SAT` solver enforces unit availability (`status == AVAILABLE`), unit type & capacity constraints (multi-unit sync + patient/crew capacity), and hard max road-travel distance/time thresholds computed via `OSMnx`. |
| **04** | **Recalculate recommendations when incidents or resource availability change** | Stateful simulation/dispatch engine triggers full CP-SAT re-optimization (`<200 ms`) whenever an incident is added/resolved, duplicate calls arrive, or a unit becomes unavailable/reassigned. |
| **05** | **Show why each allocation was recommended** | Every allocation emits structured human-readable reasoning: urgency score breakdown, ETA & road distance, capacity/type fit, coverage-preservation trade-off (e.g., why Unit B beat closer Unit A), and skipped-unit reasons. |
| **06** | **Retain human decision-making for real deployments** | Every solver output enters a **Recommended Plan (Pending Dispatcher Approval)** gate. Dispatchers can **Approve**, **Override / Swap Unit**, or **Hold** with mandatory audit logging and explicit real-deployment human-authority notice. |
| **07** | **Let users add a new incident or mark a resource unavailable, then highlight what changed in the revised plan** | Built-in **Plan Revision Diff Engine**: compares `previous_plan` vs. `revised_plan` and tags every change (`NEW_ASSIGNMENT`, `REASSIGNED`, `UNIT_SWAPPED`, `UNASSIGNED_ALERT`, `STANDBY_RELOCATED`) with visual diff badges and route highlights in the UI. |
| **08** | **Document the urgency scoring weights and let users adjust them to see the effect on rankings** | Dedicated **Urgency Weights & Sensitivity Panel**: documents all 5 weights, default rationale, and normalization formula; live sliders let users adjust weights and immediately see before-vs-after incident rank changes (`#3 → #1`) and updated dispatch allocations. |

---

## 2. Architecture & Tech Stack

* **Backend:** Python 3.13 + FastAPI + Uvicorn + Pydantic
* **Optimization Engine:** Google OR-Tools (`CP-SAT` solver, `<200 ms` time limit)
* **Road Network & Routing:** `OSMnx` + `NetworkX` (cached Seattle street graph + real fire station POIs)
* **NLP Triage & Fusion:** `scikit-learn` (TF-IDF cosine similarity) + spatiotemporal clustering (250 m / 180 s) + rule-assisted incident extraction
* **Frontend:** React + TypeScript + Vite + Tailwind CSS + `react-leaflet` + `recharts` + `lucide-react`
* **Data Sources:**
  * **Real Incident Data:** Seattle Real-Time Fire 911 Calls (`data.seattle.gov` Socrata JSON API — `kzjm-xkqj`)
  * **Real Map & Stations:** Seattle driveable street graph & fire station POIs via OpenStreetMap (`OSMnx`)
  * **Modeled Layer (per Guideline 05):** Resource capacities, service busy durations, and augmented multi-caller text bursts for deduplication/ranking demos (explicitly labeled in the UI).

---

## 3. Target Project Structure

```text
X-Force/
├── PS5_Problem_Statement.pdf
├── PS5_Round1_Evaluation_Guide.pdf
├── EXECUTION_PLAN.md
├── backend/
│   ├── requirements.txt
│   ├── data/
│   │   ├── seattle_911_surge.json      # Real historical surge windows
│   │   ├── seattle_stations.json       # Real OSM fire stations + unit fleet
│   │   └── seattle_drive.graphml       # Cached OSMnx street network
│   ├── app/
│   │   ├── main.py                     # FastAPI endpoints
│   │   ├── models.py                   # Pydantic schemas (Incident, Resource, Weights, PlanDiff, AuditLog)
│   │   ├── urgency.py                  # Requirement 02 & 08: Explicit weighted urgency scorer + rank diff
│   │   ├── nlp_triage.py               # Multi-report deduplication + unit requirement extractor
│   │   ├── routing.py                  # OSMnx shortest-path road distance/time lookup
│   │   ├── solver_greedy.py            # Baseline greedy nearest-unit dispatcher
│   │   ├── solver_cpsat.py             # Requirement 03 & 05: CP-SAT solver + coverage + explanations
│   │   ├── plan_diff.py                # Requirement 04 & 07: Plan revision diff engine
│   │   └── simulator.py                # Replay benchmark (Greedy vs. CP-SAT)
│   └── tests/
│       └── test_core.py                # Automated tests for 01-08
└── frontend/
    ├── package.json
    └── src/
        ├── App.tsx                     # Command center shell
        ├── api/client.ts               # Typed API client
        └── components/
            ├── TacticalMap.tsx         # Leaflet map: incidents, units, routes, coverage gaps, diff highlights
            ├── IncidentQueue.tsx       # Urgency-ranked incidents + factor breakdown + rank-shift badges
            ├── WeightsPanel.tsx        # Requirement 08: Documented urgency weight sliders
            ├── DispatchApproval.tsx    # Requirement 05 & 06: Reasons + Approve/Override/Hold human gate
            ├── WhatIfControls.tsx      # Requirement 07: Add Incident / Toggle Resource Unavailable + Diff Summary
            └── BenchmarkView.tsx       # Greedy vs. CP-SAT KPI comparison charts
```

---

## 4. Step-by-Step Build Phases

### Phase 0: Environment & Scaffold
1. Create `backend/` and `frontend/` directories.
2. Create Python virtual environment (`backend/.venv`) and install `fastapi`, `uvicorn`, `ortools`, `osmnx`, `networkx`, `pandas`, `scikit-learn`, `requests`, `pytest`.
3. Initialize React + TypeScript + Vite + Tailwind + `leaflet` + `recharts` + `lucide-react`.

### Phase 1: Real Data & Road-Network Cache (Req 01, 03)
1. Fetch real Seattle 911 Fire Calls (`kzjm-xkqj`) and extract 2–3 dense historical surge windows (e.g., 8–12 overlapping calls in 20 minutes).
2. Download and cache Seattle fire stations and road graph via `OSMnx`, plus fallback Haversine + road-tortuosity estimator if a custom point is outside the cached bounding box.
3. Build structured multi-type fleet records (`ALS`, `BLS`, `Engine`, `Ladder`, `Hazmat`) with `capacity`, `station_id`, `max_travel_km`, and `status`.

### Phase 2: Urgency Scoring, Weights & NLP Fusion (Req 01, 02, 08)
1. Implement `urgency.py` with 5 explicitly documented, normalized `[0, 1]` factors and configurable weights summing to `100%` (or normalized automatically):
   * `w_severity` (default `0.35`): Clinical/fire life-threat base (`Cardiac Arrest = 1.0`, `Structure Fire = 0.90`, `MVC = 0.65`, `Aid = 0.35`)
   * `w_life_safety` (default `0.25`): Estimated people affected / vulnerable facility proximity (school/hospital/highway)
   * `w_wait_time` (default `0.20`): Minutes elapsed since first report (prevents starvation)
   * `w_escalation` (default `0.10`): Hazard spread / structural escalation risk
   * `w_corroboration` (default `0.10`): Number of fused caller reports confirming urgency
2. Implement `rank_incidents(incidents, weights)` returning `urgency_score`, per-factor contribution breakdown, and rank delta vs. default weights.
3. Implement `nlp_triage.py` to deduplicate nearby/simultaneous caller texts into canonical incidents.

### Phase 3: Constraint-Based Solver, Explanations & Plan Diff (Req 03, 04, 05, 07)
1. Build `solver_greedy.py` (baseline nearest-unit dispatcher).
2. Build `solver_cpsat.py` using `OR-Tools CP-SAT`:
   * Respect unit `status == AVAILABLE`, `unit_type` match, `capacity >= incident_load`, and `road_distance_km <= unit.max_range_km` & `eta_min <= max_response_min`.
   * Optimize `sum(urgency * eta) + coverage_gap_penalty + standby_relocation_cost`.
   * Generate structured `AllocationReason` objects explaining *why* each unit was chosen and why closer units were held back if coverage preservation kicked in.
3. Build `plan_diff.py` comparing `old_plan` and `new_plan` after any incident addition, resource outage, or weight adjustment.

### Phase 4: Human-in-the-Loop Approval & Replay Benchmark (Req 06, 04)
1. Implement state machine in `main.py` maintaining `active_incidents`, `resources`, `weights`, `current_plan`, `previous_plan`, `plan_diff`, and `dispatcher_audit_log`.
2. Require explicit human action (`APPROVE`, `OVERRIDE`, `HOLD`) on recommendations, recording dispatcher notes and preserving human accountability.
3. Build `simulator.py` to compare Greedy vs. CP-SAT across real Seattle surge windows.

### Phase 5: Command-Center Frontend & End-to-End Verification
1. Wire all 8 requirements into a clean, responsive dark-ops command dashboard with interactive Leaflet map, live weight sliders, one-click "Add Surge Incident" & "Disable Unit" toggles, visual diff highlights, human approval buttons, and Greedy vs. CP-SAT benchmark charts.
2. Run `pytest` on backend constraints/latency/diffing and `npm run build` + live API verification against all 8 requirements.
