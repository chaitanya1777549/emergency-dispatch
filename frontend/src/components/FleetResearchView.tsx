import React from 'react';
import { Flame, ShieldCheck, Truck } from 'lucide-react';
import { AuditLogEntry, Incident, ResourceUnit, UnitStatus } from '../types';
import { IncidentQueue } from './IncidentQueue';
import { WhatIfControls } from './WhatIfControls';

interface Props {
  incidents: Incident[];
  resources: ResourceUnit[];
  auditLog: AuditLogEntry[];
  selectedIncidentId: string | null;
  onSelectIncident: (id: string) => void;
  onResolveIncident: (id: string) => void;
  onSplitReport: (incId: string, repId: string) => void;
  onToggleResource: (unitId: string, status: UnitStatus, reason?: string) => void;
  busy: boolean;
}

export const FleetResearchView: React.FC<Props> = ({
  incidents,
  resources,
  auditLog,
  selectedIncidentId,
  onSelectIncident,
  onResolveIncident,
  onSplitReport,
  onToggleResource,
  busy,
}) => {
  const counts = resources.reduce<Record<string, number>>((acc, r) => {
    acc[r.unit_type] = (acc[r.unit_type] || 0) + 1;
    return acc;
  }, {});

  return (
    <div className="space-y-5">
      {/* Real-World Research & AP Station Basis */}
      <div className="rounded-2xl border border-[#C9B399] bg-[#FFFDF9] p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-3xl">
            <h2 className="flex items-center gap-2 text-sm font-bold text-[#362017]">
              <ShieldCheck className="h-4 w-4 text-[#8D4E2A]" />
              Andhra Pradesh 108 EMRI, AP Fire Services &amp; APSDMA Fleet Architecture
            </h2>
            <p className="mt-1 text-xs leading-relaxed text-[#5D4037]">
              Resources are stationed at verified Visakhapatnam &amp; Vizianagaram emergency hubs (KGH, Visakhapatnam Central Fire Station, Pedda Gantyada / Gajuwaka, MVP, NAD, Madhurawada, Chittivalasa / Tagarapuvalasa, Kottavalasa, Bhogapuram, Vizianagaram GGH). Distances &amp; ETAs run offline on the 37,511-node OpenStreetMap drive graph.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {Object.entries(counts).map(([utype, cnt]) => (
              <span
                key={utype}
                className="rounded-xl border border-[#D4BFA8] bg-[#F7F0E6] px-3 py-1.5 text-xs font-bold text-[#4E2E20]"
              >
                <Truck className="mr-1 inline h-3.5 w-3.5 text-[#8D4E2A]" />
                {utype}: {cnt}
              </span>
            ))}
          </div>
        </div>
      </div>

      {/* Controls + Detailed Ranked Queue */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="lg:col-span-7">
          <WhatIfControls
            resources={resources}
            busy={busy}
            onToggleResource={onToggleResource}
          />
        </div>

        <div className="lg:col-span-5">
          <div className="mb-2 flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-[#4E2E20]">
            <Flame className="h-4 w-4 text-[#8D4E2A]" />
            Urgency-Ranked Incident Queue &amp; Audio Evidence
          </div>
          <IncidentQueue
            incidents={incidents}
            selectedIncidentId={selectedIncidentId}
            onSelectIncident={onSelectIncident}
            onResolveIncident={onResolveIncident}
            onSplitReport={onSplitReport}
          />
        </div>
      </div>

      {/* Human & System Audit Trail */}
      <div className="rounded-2xl border border-[#C9B399] bg-[#FFFDF9] p-5 shadow-sm">
        <h3 className="mb-3 text-xs font-bold uppercase tracking-wide text-[#4E2E20]">
          Dispatcher Decision &amp; Revision Audit Log
        </h3>
        <div className="max-h-48 overflow-y-auto text-xs">
          <table className="w-full text-left">
            <thead className="border-b border-[#E4D9CA] text-[11px] text-[#795548]">
              <tr>
                <th className="py-1.5 pr-3">Time</th>
                <th className="py-1.5 pr-3">Plan</th>
                <th className="py-1.5 pr-3">Action</th>
                <th className="py-1.5 pr-3">Actor</th>
                <th className="py-1.5">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#EFE6D8] text-[#3E2723]">
              {auditLog.map((a, idx) => (
                <tr key={idx}>
                  <td className="py-1.5 pr-3 font-mono text-[11px] text-[#8D6E63]">
                    {a.timestamp.slice(11, 19)}Z
                  </td>
                  <td className="py-1.5 pr-3 font-mono text-[11px] font-semibold text-[#8D4E2A]">
                    v{a.plan_version}
                  </td>
                  <td className="py-1.5 pr-3 font-semibold">{a.action}</td>
                  <td className="py-1.5 pr-3">{a.dispatcher_name}</td>
                  <td className="py-1.5 text-[#6D4C41]">{a.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
