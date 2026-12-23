import React, { useEffect, useState } from 'react';
import { RotateCcw, SlidersHorizontal } from 'lucide-react';
import { UrgencyWeights, WeightFactorDoc } from '../types';

interface Props {
  weights: UrgencyWeights;
  normalizedWeights: Record<string, number>;
  weightDocs: WeightFactorDoc[];
  onApplyWeights: (w: UrgencyWeights) => void;
  busy: boolean;
}

const DEFAULT_W: UrgencyWeights = {
  severity: 0.35,
  life_safety: 0.25,
  wait_time: 0.20,
  escalation: 0.10,
  corroboration: 0.10,
};

export const WeightsPanel: React.FC<Props> = ({
  weights,
  normalizedWeights,
  weightDocs,
  onApplyWeights,
  busy,
}) => {
  const [draft, setDraft] = useState<UrgencyWeights>(weights);

  useEffect(() => {
    setDraft(weights);
  }, [weights]);

  const applyPreset = (preset: UrgencyWeights) => {
    setDraft(preset);
    onApplyWeights(preset);
  };

  return (
    <div className="rounded-2xl border border-[#DFD3C3] bg-white p-5 shadow-sm">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-2 text-sm font-bold text-[#3E2723]">
            <SlidersHorizontal className="h-4 w-4 text-[#8D4E2A]" />
            Urgency Scoring Weights (Req 02 &amp; 08)
          </h2>
          <p className="text-xs text-[#6D4C41]">
            Documented formulas — adjust sliders to see live rank changes.
          </p>
        </div>
        <button
          type="button"
          onClick={() => applyPreset(DEFAULT_W)}
          disabled={busy}
          className="flex items-center gap-1 rounded-lg border border-[#DFD3C3] bg-[#FAF6F0] px-2.5 py-1.5 text-xs font-medium text-[#4E342E] hover:bg-[#EFE6D8]"
        >
          <RotateCcw className="h-3.5 w-3.5" /> Reset
        </button>
      </div>

      <div className="mb-4 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() =>
            applyPreset({ severity: 0.65, life_safety: 0.15, wait_time: 0.05, escalation: 0.10, corroboration: 0.05 })
          }
          className="rounded-lg border border-[#DFD3C3] bg-[#FAF6F0] px-2.5 py-1 text-xs font-medium text-[#4E342E] hover:bg-[#EFE6D8]"
        >
          Clinical Severity Focus
        </button>
        <button
          type="button"
          onClick={() =>
            applyPreset({ severity: 0.10, life_safety: 0.10, wait_time: 0.70, escalation: 0.05, corroboration: 0.05 })
          }
          className="rounded-lg border border-[#DFD3C3] bg-[#FAF6F0] px-2.5 py-1 text-xs font-medium text-[#4E342E] hover:bg-[#EFE6D8]"
        >
          Wait-Time Anti-Starvation
        </button>
        <button
          type="button"
          onClick={() =>
            applyPreset({ severity: 0.15, life_safety: 0.60, wait_time: 0.10, escalation: 0.10, corroboration: 0.05 })
          }
          className="rounded-lg border border-[#DFD3C3] bg-[#FAF6F0] px-2.5 py-1 text-xs font-medium text-[#4E342E] hover:bg-[#EFE6D8]"
        >
          Mass-Casualty Focus
        </button>
      </div>

      <div className="space-y-3">
        {weightDocs.map((doc) => {
          const key = doc.key as keyof UrgencyWeights;
          const val = draft[key];
          const normPct = ((normalizedWeights[doc.key] || 0) * 100).toFixed(0);
          return (
            <div key={doc.key} className="rounded-xl border border-[#E4D9CA] bg-[#FAF6F0] p-3">
              <div className="flex items-center justify-between text-xs">
                <span className="font-semibold text-[#2C1B18]">{doc.label}</span>
                <span className="font-mono font-semibold text-[#8D4E2A]">
                  {val.toFixed(2)} (Norm: {normPct}%)
                </span>
              </div>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={val}
                onChange={(e) =>
                  setDraft((prev) => ({ ...prev, [key]: parseFloat(e.target.value) }))
                }
                className="mt-2 w-full accent-[#5D4037]"
              />
              <p className="mt-1 text-[11px] text-[#6D4C41]">{doc.description}</p>
              <p className="mt-0.5 font-mono text-[10px] text-[#8D6E63]">{doc.formula_note}</p>
            </div>
          );
        })}
      </div>

      <button
        type="button"
        disabled={busy}
        onClick={() => onApplyWeights(draft)}
        className="mt-4 w-full rounded-xl bg-[#4E342E] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#3E2723] disabled:opacity-50"
      >
        {busy ? 'Recalculating Rankings...' : 'Apply Custom Weights & Recalculate'}
      </button>
    </div>
  );
};
