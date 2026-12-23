import React, { useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Scissors,
  Users,
  Volume2,
} from 'lucide-react';
import { resolveApiUrl } from '../api/client';
import { Incident } from '../types';

interface Props {
  incidents: Incident[];
  selectedIncidentId: string | null;
  onSelectIncident: (id: string) => void;
  onResolveIncident: (id: string) => void;
  onSplitReport: (incidentId: string, reportId: string) => void;
}

const FACTOR_COLORS: Record<string, string> = {
  severity: 'bg-[#2B1810]',
  life_safety: 'bg-[#5C3422]',
  wait_time: 'bg-[#8B4D2B]',
  escalation: 'bg-[#B07A4F]',
  corroboration: 'bg-[#D5BEA4]',
};

export const IncidentQueue: React.FC<Props> = ({
  incidents,
  selectedIncidentId,
  onSelectIncident,
  onResolveIncident,
  onSplitReport,
}) => {
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const openIncidents = incidents.filter((i) => i.status !== 'RESOLVED');

  return (
    <div className="space-y-3">
      {openIncidents.map((inc) => {
        const isSelected = inc.id === selectedIncidentId;
        const isExpanded = expandedId === inc.id;
        return (
          <div
            key={inc.id}
            onClick={() => onSelectIncident(inc.id)}
            className={`cursor-pointer rounded-xl border p-4 transition ${
              isSelected
                ? 'border-[#6D4C41] bg-[#FAF6F0] shadow-sm'
                : 'border-[#E4D9CA] bg-white hover:border-[#C8B6A6]'
            }`}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded-md bg-[#4E342E] px-2 py-0.5 text-xs font-bold text-white">
                    #{inc.urgency_rank}
                  </span>
                  {inc.rank_delta > 0 && (
                    <span className="flex items-center gap-0.5 rounded border border-[#CBB59D] bg-[#F5EDE2] px-1.5 py-0.5 text-[11px] font-semibold text-[#362017]">
                      <ArrowUp className="h-3 w-3" />+{inc.rank_delta}
                    </span>
                  )}
                  {inc.rank_delta < 0 && (
                    <span className="flex items-center gap-0.5 rounded border border-[#DFD3C3] bg-[#FAF6F0] px-1.5 py-0.5 text-[11px] font-semibold text-[#6D4C41]">
                      <ArrowDown className="h-3 w-3" />{inc.rank_delta}
                    </span>
                  )}
                  <span className="truncate text-sm font-semibold text-[#2C1B18]">{inc.title}</span>
                </div>

                <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-[#6D4C41]">
                  <span className="font-medium text-[#8D4E2A]">{inc.district}</span>
                  <span>•</span>
                  <span className="flex items-center gap-1">
                    <Users className="h-3.5 w-3.5" /> {inc.people_affected}
                  </span>
                  <span>•</span>
                  <span>{inc.wait_minutes.toFixed(0)}m wait</span>
                  {inc.report_count > 1 && (
                    <span className="rounded-full bg-[#EFE6D8] px-2 py-0.5 text-[10px] font-semibold text-[#4E342E]">
                      {inc.report_count} calls fused
                    </span>
                  )}
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-2">
                <div className="text-right">
                  <div className="text-[10px] uppercase tracking-wide text-[#8D6E63]">Urgency</div>
                  <div className="text-base font-bold text-[#4E342E]">
                    {inc.urgency_score.toFixed(1)}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onResolveIncident(inc.id);
                  }}
                  title="Mark Resolved"
                  className="rounded-lg border border-[#DFD3C3] bg-[#FAF6F0] p-1.5 text-[#6D4C41] hover:border-[#4E2E20] hover:text-[#2B1810]"
                >
                  <CheckCircle2 className="h-4 w-4" />
                </button>
              </div>
            </div>

            <div className="mt-3 flex h-1.5 w-full overflow-hidden rounded-full bg-[#EFE6D8]">
              {Object.entries(inc.factor_breakdown).map(([key, pts]) => (
                <div
                  key={key}
                  style={{ width: `${Math.max(1, pts)}%` }}
                  className={FACTOR_COLORS[key] || 'bg-[#8D6E63]'}
                  title={`${key}: ${pts.toFixed(1)} pts`}
                />
              ))}
            </div>

            <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(inc.required_units).map(([utype, cnt]) => (
                  <span
                    key={utype}
                    className="rounded-md border border-[#E4D9CA] bg-[#FAF6F0] px-2 py-0.5 text-[11px] font-medium text-[#4E342E]"
                  >
                    {utype} ×{cnt}
                  </span>
                ))}
              </div>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setExpandedId(isExpanded ? null : inc.id);
                }}
                className="flex items-center gap-1 text-xs font-medium text-[#795548] hover:text-[#3E2723]"
              >
                {inc.fused_reports.some((r) => r.audio_url) && <Volume2 className="h-3.5 w-3.5 text-[#8D4E2A]" />}
                {isExpanded ? 'Hide Details' : 'Details & Calls'}
                {isExpanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              </button>
            </div>

            {isExpanded && (
              <div
                onClick={(e) => e.stopPropagation()}
                className="mt-3 space-y-2 rounded-lg border border-[#E4D9CA] bg-[#FAF6F0] p-3 text-xs"
              >
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-[#6D4C41]">
                  {Object.entries(inc.factor_breakdown).map(([k, v]) => (
                    <span key={k}>
                      {k.replace('_', ' ')}: <b className="text-[#2C1B18]">{v.toFixed(1)}</b>
                    </span>
                  ))}
                  <span>• Cap ≥ {inc.required_capacity}</span>
                </div>

                {inc.fused_reports.length > 0
                  ? inc.fused_reports.map((rep) => (
                      <div key={rep.report_id} className="rounded-lg border border-[#E4D9CA] bg-white p-2.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-[#3E2723]">
                            {rep.audio_filename || rep.report_id} • {rep.extracted_location}
                          </span>
                          {inc.fused_reports.length > 1 && (
                            <button
                              type="button"
                              onClick={() => onSplitReport(inc.id, rep.report_id)}
                              className="flex items-center gap-1 rounded border border-[#CBB59D] bg-[#F5EDE2] px-2 py-0.5 text-[11px] font-medium text-[#4E2E20]"
                            >
                              <Scissors className="h-3 w-3" /> Split Out
                            </button>
                          )}
                        </div>
                        <p className="mt-1 text-[#4E342E]">"{rep.caller_text}"</p>
                        {rep.audio_url && (
                          <audio controls src={resolveApiUrl(rep.audio_url)} className="mt-2 h-8 w-full" />
                        )}
                      </div>
                    ))
                  : inc.fused_texts.map((t, idx) => (
                      <div key={idx} className="text-[#4E342E]">
                        • "{t}"
                      </div>
                    ))}
              </div>
            )}
          </div>
        );
      })}

      {openIncidents.length === 0 && (
        <div className="rounded-xl border border-dashed border-[#C8B6A6] bg-white/80 p-8 text-center text-xs text-[#6D4C41]">
          No active incidents. Send voice calls or text incidents from the Intake Portal or "+ Add Incident" below the map.
        </div>
      )}
    </div>
  );
};
