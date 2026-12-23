import React from 'react';
import { Radio, Truck, Wrench } from 'lucide-react';
import { ResourceUnit, UnitStatus } from '../types';

interface Props {
  resources: ResourceUnit[];
  onToggleResource: (unitId: string, status: UnitStatus, reason?: string) => void;
  busy: boolean;
}

export const WhatIfControls: React.FC<Props> = ({
  resources,
  onToggleResource,
  busy,
}) => {
  return (
    <div className="rounded-2xl border border-[#DFD3C3] bg-white p-5 shadow-sm">
      <h2 className="mb-1 flex items-center gap-2 text-sm font-bold text-[#3E2723]">
        <Truck className="h-4 w-4 text-[#8D4E2A]" />
        Fleet Availability ({resources.filter((r) => r.status === 'AVAILABLE').length}/{resources.length} Standby)
      </h2>
      <p className="mb-4 text-xs text-[#6D4C41]">
        Mark any vehicle unavailable to trigger automatic CP-SAT rerouting and commander review. Use the dedicated <b>+ Intake Screen</b> to submit new voice or text incidents.
      </p>

      <div className="grid max-h-[380px] grid-cols-1 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
        {resources.map((u) => {
          const isAvail = u.status === 'AVAILABLE';
          return (
            <div
              key={u.id}
              className={`flex items-center justify-between rounded-lg border px-3 py-2 text-xs ${
                isAvail
                  ? 'border-[#E4D9CA] bg-[#FAF6F0]'
                  : 'border-[#7A4B36] bg-[#EFE3D3]'
              }`}
            >
              <div className="min-w-0">
                <div className="truncate font-semibold text-[#2C1B18]">{u.callsign}</div>
                <div className="truncate text-[10px] text-[#795548]">
                  {u.unit_type} • {u.district} ({u.status})
                </div>
              </div>

              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  onToggleResource(
                    u.id,
                    isAvail ? 'UNAVAILABLE' : 'AVAILABLE',
                    isAvail ? 'Mechanical breakdown / hospital hold' : undefined
                  )
                }
                className={`ml-2 flex shrink-0 items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium ${
                  isAvail
                    ? 'border border-[#CBB59D] bg-white text-[#5C3422] hover:bg-[#FAF3E8]'
                    : 'border border-[#5C3422] bg-[#362017] text-[#FFFDF9] hover:bg-[#2B1810]'
                }`}
              >
                {isAvail ? (
                  <>
                    <Wrench className="h-3 w-3" /> Disable
                  </>
                ) : (
                  <>
                    <Radio className="h-3 w-3" /> Restore
                  </>
                )}
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
};
