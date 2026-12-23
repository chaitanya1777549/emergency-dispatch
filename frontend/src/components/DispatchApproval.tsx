import React, { useState } from 'react';
import {
  ArrowRightLeft,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Pause,
  PhoneCall,
  Scissors,
  ShieldAlert,
  Sparkles,
  UserCheck,
} from 'lucide-react';
import { resolveApiUrl } from '../api/client';
import { AllocationRecommendation, DispatchPlan, Incident, ResourceUnit } from '../types';

interface Props {
  plan: DispatchPlan;
  incidents: Incident[];
  activeMissions?: AllocationRecommendation[];
  resources: ResourceUnit[];
  onIncidentDecision: (
    incidentId: string,
    payload: {
      decision: 'APPROVE' | 'HOLD';
      dispatcher_name: string;
      note?: string;
    }
  ) => Promise<boolean>;
  onDecision: (
    allocationId: string,
    payload: {
      decision: 'APPROVE' | 'OVERRIDE' | 'HOLD';
      dispatcher_name: string;
      override_unit_id?: string;
      note?: string;
    }
  ) => Promise<boolean>;
  onResolveIncident: (incidentId: string) => Promise<boolean>;
  onSplitReport?: (incidentId: string, reportId: string) => Promise<boolean>;
  busy: boolean;
}

export const DispatchApproval: React.FC<Props> = ({
  plan,
  incidents,
  activeMissions = [],
  resources,
  onIncidentDecision,
  onDecision,
  onResolveIncident,
  onSplitReport,
  busy,
}) => {
  const [overrideTarget, setOverrideTarget] = useState<string | null>(null);
  const [overrideUnitId, setOverrideUnitId] = useState<string>('');
  const [dispatcherName, setDispatcherName] = useState<string>('Commander-01');
  const [overrideNote, setOverrideNote] = useState<string>('');
  const [expandedIncident, setExpandedIncident] = useState<string | null>(null);
  const [lastActionBanner, setLastActionBanner] = useState<string | null>(null);

  const changedIncIds = new Set(
    plan.diff_from_previous
      .filter((d) => d.incident_id && ['ADDED', 'UNIT_CHANGED'].includes(d.change_type))
      .map((d) => d.incident_id as string)
  );

  const availableUnits = resources.filter((u) => u.status === 'AVAILABLE');
  const pendingAllocations = plan.allocations.filter(
    (a) => a.approval_status === 'PENDING_HUMAN' || a.approval_status === 'HELD'
  );

  // Group pending allocations by incident_id -> ONE unified card & ONE approval per incident
  const pendingGroupsMap = new Map<string, AllocationRecommendation[]>();
  pendingAllocations.forEach((alloc) => {
    const list = pendingGroupsMap.get(alloc.incident_id) || [];
    list.push(alloc);
    pendingGroupsMap.set(alloc.incident_id, list);
  });
  const pendingGroups = Array.from(pendingGroupsMap.values()).sort(
    (a, b) => a[0].urgency_rank - b[0].urgency_rank
  );

  // Group active dispatched missions by incident_id
  const activeGroupsMap = new Map<string, AllocationRecommendation[]>();
  activeMissions.forEach((m) => {
    const list = activeGroupsMap.get(m.incident_id) || [];
    list.push(m);
    activeGroupsMap.set(m.incident_id, list);
  });
  const activeGroups = Array.from(activeGroupsMap.values());

  const pendingUnitIds = new Set(pendingAllocations.map((a) => a.unit_id));
  const remainingStandbyCount = availableUnits.filter((u) => !pendingUnitIds.has(u.id)).length;
  const incidentById = new Map(incidents.map((i) => [i.id, i]));

  return (
    <div className="space-y-4">
      {/* Executive Human Approval Gate Header */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[#5C3422] bg-[#362017] px-4 py-3 text-[#FAF4EC] shadow-sm">
        <div className="flex items-center gap-2.5 text-sm font-semibold">
          <UserCheck className="h-4 w-4 shrink-0 text-[#E6C9A8]" />
          <span>
            {pendingGroups.length > 0
              ? `Commander Review Required (${pendingGroups.length} Pending)`
              : `All Existing Incidents Allocated (${activeGroups.length} Active)`}
          </span>
        </div>
        <input
          type="text"
          value={dispatcherName}
          onChange={(e) => setDispatcherName(e.target.value)}
          className="w-32 rounded-lg border border-[#7A4B36] bg-[#2B1810] px-2.5 py-1 text-xs font-medium text-[#FAF4EC] focus:outline-none"
          title="Commander ID"
        />
      </div>

      {/* Confirmation Banner */}
      {lastActionBanner && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-[#8B4D2B] bg-[#FAF3E8] px-4 py-2.5 text-xs font-semibold text-[#362017] shadow-sm">
          <span className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-[#5C3422]" />
            {lastActionBanner}
          </span>
          <button
            type="button"
            onClick={() => setLastActionBanner(null)}
            className="text-xs font-bold text-[#6D3B1E] hover:underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Resource Shortfalls */}
      {plan.unmet_incidents.length > 0 && (
        <div className="rounded-2xl border border-[#8B4D2B] bg-[#F5EDE2] p-4 text-xs leading-relaxed text-[#2B1810]">
          <div className="mb-1 flex items-center gap-2 font-bold text-[#362017]">
            <ShieldAlert className="h-4 w-4 text-[#7A4B36]" />
            Additional Standby Units Needed ({plan.unmet_incidents.length})
          </div>
          {plan.unmet_incidents.map((u) => (
            <div key={u.incident_id} className="mt-1">
              <b>{u.incident_title}:</b>{' '}
              {Object.entries(u.missing_units)
                .map(([k, v]) => `${k} ×${v}`)
                .join(', ')}{' '}
              unavailable within range.
            </div>
          ))}
        </div>
      )}

      {/* Pending Incident Recommendations (Only shown when a new incident or change requires approval) */}
      {pendingGroups.map((group) => {
        const lead = group[0];
        const isChanged = changedIncIds.has(lead.incident_id);
        const isExpanded = expandedIncident === lead.incident_id;
        const anyHeld = group.some((a) => a.approval_status === 'HELD');
        const minEta = Math.round(Math.min(...group.map((a) => a.eta_min)));
        const maxEta = Math.round(Math.max(...group.map((a) => a.eta_min)));

        const relevantDiffs = plan.diff_from_previous.filter(
          (d) => d.incident_id === lead.incident_id || d.change_type === 'RELOCATED'
        );
        const incObj = incidentById.get(lead.incident_id);
        const fusedReports = incObj?.fused_reports || [];
        const totalReports = Math.max(incObj?.report_count || 1, fusedReports.length);

        return (
          <div
            key={lead.incident_id}
            className={`rounded-2xl border-2 p-5 shadow-sm transition ${
              isChanged
                ? 'border-[#8B4D2B] bg-[#FFFDF9]'
                : 'border-[#CBB59D] bg-[#FFFDF9]'
            }`}
          >
            {/* Header & Incident Title */}
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-[#8B4D2B]">
                  <Sparkles className="h-3.5 w-3.5" />
                  Action Proposed for Commander Approval
                </div>
                <h3 className="mt-1 text-base font-bold leading-snug text-[#2B1810]">
                  #{lead.urgency_rank} {lead.incident_title}
                </h3>
              </div>
              <span className="shrink-0 rounded-full border border-[#CBB59D] bg-[#F5EDE2] px-3 py-1 text-[11px] font-bold uppercase tracking-wide text-[#4E2E20]">
                {anyHeld ? 'On Hold' : 'Awaiting Approval'}
              </span>
            </div>

            {/* Section 1: What to Dispatch */}
            <div className="mt-4 rounded-xl border border-[#E5D5C0] bg-[#FAF3E8] p-3.5">
              <div className="text-[11px] font-bold uppercase tracking-wider text-[#6D4C41]">
                Recommended Dispatch
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {group.map((alloc) => {
                  const isAmb = alloc.unit_type === '108-ALS' || alloc.unit_type === '108-BLS';
                  return (
                    <span
                      key={alloc.allocation_id}
                      className={`rounded-lg px-3 py-1 text-xs font-bold text-[#FFFDF9] ${
                        isAmb ? 'bg-[#362017]' : 'bg-[#8B4D2B]'
                      }`}
                    >
                      {alloc.unit_callsign} • ~{Math.round(alloc.eta_min)} min
                    </span>
                  );
                })}
              </div>
              <p className="mt-2 text-xs leading-relaxed text-[#4E2E20]">
                {group.length === 1
                  ? `Dispatch ${lead.unit_callsign} from ${lead.station_name} along a ${lead.distance_km.toFixed(1)} km road corridor (estimated arrival ~${minEta} min).`
                  : `Coordinate ${group.length} units simultaneously from nearby hubs (arrival window ${minEta}–${maxEta} min).`}
              </p>
            </div>

            {/* Section 2: Why the System Insists on This Action */}
            <div className="mt-3 rounded-xl border border-[#E5D5C0] bg-[#FFFDF9] p-3.5">
              <div className="flex items-center justify-between gap-2">
                <div className="text-[11px] font-bold uppercase tracking-wider text-[#6D4C41]">
                  Why This Action Is Recommended
                </div>
                <button
                  type="button"
                  onClick={() => setExpandedIncident(isExpanded ? null : lead.incident_id)}
                  className="flex shrink-0 items-center gap-1 text-xs font-semibold text-[#7A4B36] hover:underline"
                >
                  {isExpanded ? 'Hide Unit Breakdown' : 'View Full Rationale'}
                  {isExpanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                </button>
              </div>
              <p className="mt-1.5 text-[13px] leading-relaxed text-[#2B1810]">
                {lead.coverage_impact_note}
              </p>
              {lead.reasons.length > 0 && (
                <p className="mt-1.5 text-xs leading-relaxed text-[#5D4037]">
                  {lead.reasons[0]}
                </p>
              )}

              {isExpanded && (
                <div className="mt-3 space-y-2.5 border-t border-[#E5D5C0] pt-3 text-xs text-[#4E2E20]">
                  {group.map((alloc) => (
                    <div key={alloc.allocation_id} className="rounded-xl border border-[#E5D5C0] bg-[#FAF3E8] p-3">
                      <div className="flex items-center justify-between font-bold text-[#2B1810]">
                        <span>
                          {alloc.unit_callsign} — {alloc.station_name} (~{Math.round(alloc.eta_min)} min)
                        </span>
                        <button
                          type="button"
                          onClick={() => {
                            setOverrideTarget(
                              overrideTarget === alloc.allocation_id ? null : alloc.allocation_id
                            );
                            const alt = availableUnits.find((u) => u.id !== alloc.unit_id);
                            setOverrideUnitId(alt ? alt.id : '');
                          }}
                          className="flex items-center gap-1 text-xs font-semibold text-[#7A4B36] hover:underline"
                        >
                          <ArrowRightLeft className="h-3.5 w-3.5" /> Swap Unit
                        </button>
                      </div>
                      <ul className="mt-2 list-disc space-y-1 pl-4 leading-relaxed text-[#4E2E20]">
                        {alloc.reasons.map((r, i) => (
                          <li key={i}>{r}</li>
                        ))}
                      </ul>
                      {alloc.alternatives_considered.length > 0 && (
                        <div className="mt-2 rounded-lg bg-[#FFFDF9] px-2.5 py-2 text-xs leading-relaxed text-[#5D4037]">
                          <b className="text-[#362017]">Other nearby units:</b>{' '}
                          {alloc.alternatives_considered.join(' ')}
                        </div>
                      )}
                      {overrideTarget === alloc.allocation_id && (
                        <div className="mt-2.5 flex flex-wrap items-center gap-2 rounded-lg border border-[#CBB59D] bg-[#FFFDF9] p-2">
                          <select
                            value={overrideUnitId}
                            onChange={(e) => setOverrideUnitId(e.target.value)}
                            className="rounded border border-[#CBB59D] bg-[#FAF3E8] px-2 py-1 text-xs text-[#2B1810]"
                          >
                            {availableUnits.map((u) => (
                              <option key={u.id} value={u.id}>
                                {u.callsign} ({u.unit_type})
                              </option>
                            ))}
                          </select>
                          <input
                            type="text"
                            placeholder="Reason for manual swap..."
                            value={overrideNote}
                            onChange={(e) => setOverrideNote(e.target.value)}
                            className="flex-1 rounded border border-[#CBB59D] bg-[#FAF3E8] px-2 py-1 text-xs text-[#2B1810]"
                          />
                          <button
                            type="button"
                            disabled={!overrideUnitId || busy}
                            onClick={async () => {
                              const ok = await onDecision(alloc.allocation_id, {
                                decision: 'OVERRIDE',
                                dispatcher_name: dispatcherName.trim() || 'Commander-01',
                                override_unit_id: overrideUnitId,
                                note: overrideNote || 'Manual commander unit swap',
                              });
                              if (ok) {
                                setLastActionBanner(`Manually reassigned ${lead.incident_title}.`);
                              }
                              setOverrideTarget(null);
                              setOverrideNote('');
                            }}
                            className="rounded bg-[#5C3422] px-3 py-1 text-xs font-semibold text-white hover:bg-[#362017]"
                          >
                            Confirm Swap
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Section 3: Call Fusion & Corroboration Proof (when multiple calls merged into 1 incident) */}
            {totalReports > 1 && (
              <div className="mt-3 rounded-xl border border-[#8B4D2B]/50 bg-[#F5EDE2] p-3.5 text-xs text-[#2B1810]">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 font-bold text-[#362017]">
                    <PhoneCall className="h-3.5 w-3.5 text-[#7A4B36]" />
                    {totalReports} Incoming Reports Fused into 1 Incident
                  </div>
                  <span className="rounded-full bg-[#362017] px-2.5 py-0.5 text-[10px] font-bold text-[#FFFDF9]">
                    DUPLICATE PREVENTION
                  </span>
                </div>
                <p className="mt-1 leading-relaxed text-[#4E2E20]">
                  Matched on location, emergency category, and semantic meaning so units are recommended once instead of {totalReports} separate times.
                </p>
                {fusedReports.length > 0 && (
                  <div className="mt-2 space-y-1.5">
                    {fusedReports.map((rep, rIdx) => (
                      <div
                        key={rep.report_id}
                        className="rounded-lg border border-[#D5BEA4] bg-[#FFFDF9] px-3 py-2"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11px] font-bold text-[#362017]">
                            Call #{rIdx + 1} • {rep.extracted_location}
                          </span>
                          {fusedReports.length > 1 && onSplitReport && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => onSplitReport(lead.incident_id, rep.report_id)}
                              className="flex items-center gap-1 rounded border border-[#CBB59D] bg-[#FAF3E8] px-2 py-0.5 text-[10px] font-semibold text-[#5C3422] hover:bg-[#EFE3D3]"
                              title="Split this call out if it is actually a separate incident"
                            >
                              <Scissors className="h-3 w-3" /> Separate Call
                            </button>
                          )}
                        </div>
                        <p className="mt-0.5 text-xs text-[#4E2E20]">"{rep.caller_text}"</p>
                        {rep.audio_url && (
                          <audio controls src={resolveApiUrl(rep.audio_url)} className="mt-1.5 h-7 w-full" />
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Section 4: Effects & Changes */}
            <div className="mt-3 rounded-xl border border-[#E5D5C0] bg-[#FAF3E8] p-3.5 text-xs leading-relaxed text-[#4E2E20]">
              <div className="text-[11px] font-bold uppercase tracking-wider text-[#6D4C41]">
                Operational Effect &amp; Fleet Impact
              </div>
              <p className="mt-1">
                Approving this dispatch commits <b>{group.length} unit(s)</b> to active response, keeps{' '}
                <b>{remainingStandbyCount} standby unit(s)</b> free across Visakhapatnam and Vizianagaram, and brings total active dispatches to{' '}
                <b>{activeGroups.length + 1}</b>.
              </p>
              {relevantDiffs.length > 0 && (
                <div className="mt-1.5 space-y-1 border-t border-[#E5D5C0] pt-1.5 text-[#5D4037]">
                  {relevantDiffs.slice(0, 2).map((d, idx) => (
                    <div key={idx}>• {d.details}</div>
                  ))}
                </div>
              )}
            </div>

            {/* Single Approval Row */}
            <div className="mt-4 flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  const ok = await onIncidentDecision(lead.incident_id, {
                    decision: 'APPROVE',
                    dispatcher_name: dispatcherName.trim() || 'Commander-01',
                    note: `Approved ${group.length} unit(s) for dispatch`,
                  });
                  if (ok) {
                    setLastActionBanner(
                      `Approved & dispatched ${group.map((a) => a.unit_callsign).join(', ')} to ${lead.incident_title}.`
                    );
                  }
                }}
                className="flex items-center gap-2 rounded-xl bg-[#362017] px-5 py-2 text-xs font-bold text-[#FFFDF9] shadow-sm hover:bg-[#2B1810] disabled:opacity-50"
              >
                <Check className="h-4 w-4" />
                {group.length > 1
                  ? `Approve & Dispatch All (${group.length} Units)`
                  : 'Approve & Dispatch'}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  const ok = await onIncidentDecision(lead.incident_id, {
                    decision: 'HOLD',
                    dispatcher_name: dispatcherName.trim() || 'Commander-01',
                    note: 'Held by commander',
                  });
                  if (ok) {
                    setLastActionBanner(`Placed '${lead.incident_title}' on hold.`);
                  }
                }}
                className="flex items-center gap-1.5 rounded-xl border border-[#CBB59D] bg-[#FFFDF9] px-4 py-2 text-xs font-semibold text-[#5C3422] hover:bg-[#FAF3E8] disabled:opacity-50"
              >
                <Pause className="h-3.5 w-3.5" /> Hold
              </button>
            </div>
          </div>
        );
      })}

      {/* Standby notice when all current incidents are already dispatched */}
      {pendingGroups.length === 0 && (
        <div className="rounded-2xl border border-[#CBB59D] bg-[#FFFDF9] p-5 shadow-sm">
          <div className="text-sm font-bold text-[#2B1810]">
            Standing By for New Emergencies
          </div>
          <p className="mt-1 text-xs leading-relaxed text-[#5D4037]">
            All active incidents are allocated and en route, with <b>{availableUnits.length} standby units</b> ready across Visakhapatnam and Vizianagaram. Send a new voice or text report from the <b>Intake Screen</b> to trigger live optimization and commander review.
          </p>
        </div>
      )}

      {/* Active En-Route Missions */}
      {activeGroups.length > 0 && (
        <div className="rounded-2xl border border-[#CBB59D] bg-[#FAF3E8] p-4 shadow-sm">
          <div className="mb-2.5 flex items-center justify-between text-xs font-bold uppercase tracking-wider text-[#4E2E20]">
            <span>Allocated &amp; En-Route Incidents ({activeGroups.length})</span>
            <span className="rounded-full bg-[#5C3422] px-2.5 py-0.5 text-[10px] text-[#FFFDF9]">
              ACTIVE
            </span>
          </div>
          <div className="space-y-2">
            {activeGroups.map((group) => {
              const first = group[0];
              return (
                <div
                  key={first.incident_id}
                  className="flex items-center justify-between gap-3 rounded-xl border border-[#E5D5C0] bg-[#FFFDF9] px-3.5 py-2.5 text-xs"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded bg-[#5C3422] px-2 py-0.5 text-[10px] font-bold text-[#FFFDF9]">
                        EN ROUTE
                      </span>
                      <b className="truncate text-[#2B1810]">{first.incident_title}</b>
                    </div>
                    <div className="mt-1 text-xs text-[#5D4037]">
                      Assigned: <b className="text-[#362017]">{group.map((m) => m.unit_callsign).join(', ')}</b> •{' '}
                      {first.approved_by || 'Commander-01'}
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={async () => {
                      const ok = await onResolveIncident(first.incident_id);
                      if (ok) {
                        setLastActionBanner(`Completed '${first.incident_title}' — units returned to standby.`);
                      }
                    }}
                    className="flex shrink-0 items-center gap-1 rounded-lg border border-[#CBB59D] bg-[#FAF3E8] px-3 py-1.5 text-xs font-semibold text-[#4E2E20] hover:bg-[#EFE4D4] disabled:opacity-50"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> Complete
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};
