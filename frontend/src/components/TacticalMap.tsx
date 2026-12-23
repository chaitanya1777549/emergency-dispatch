import React, { useEffect, useRef } from 'react';
import L from 'leaflet';
import { LocateFixed } from 'lucide-react';
import { AllocationRecommendation, DispatchPlan, Incident, ResourceUnit } from '../types';

interface Props {
  incidents: Incident[];
  resources: ResourceUnit[];
  plan: DispatchPlan;
  activeMissions?: AllocationRecommendation[];
  selectedIncidentId: string | null;
  onSelectIncident: (id: string) => void;
}

// Strict geographic lock covering ONLY Visakhapatnam & Vizianagaram districts
const DISTRICT_MAX_BOUNDS = L.latLngBounds([17.52, 82.95], [18.68, 83.78]);
const CORRIDOR_DEFAULT_BOUNDS = L.latLngBounds([17.66, 83.16], [18.15, 83.52]);

export const TacticalMap: React.FC<Props> = ({
  incidents,
  resources,
  plan,
  activeMissions = [],
  selectedIncidentId,
  onSelectIncident,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerRef = useRef<L.LayerGroup | null>(null);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = L.map(containerRef.current, {
      center: [17.90, 83.34],
      zoom: 10.5,
      minZoom: 10,
      maxZoom: 18,
      zoomSnap: 0.5,
      zoomDelta: 0.5,
      maxBounds: DISTRICT_MAX_BOUNDS,
      maxBoundsViscosity: 1.0,
      zoomControl: true,
      attributionControl: false,
    });
    map.fitBounds(CORRIDOR_DEFAULT_BOUNDS, { padding: [20, 20] });
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 18,
      minZoom: 10,
      bounds: DISTRICT_MAX_BOUNDS,
    }).addTo(map);
    const lg = L.layerGroup().addTo(map);
    mapRef.current = map;
    layerRef.current = lg;

    return () => {
      map.remove();
      mapRef.current = null;
      layerRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!selectedIncidentId || !mapRef.current) return;
    const target = incidents.find((i) => i.id === selectedIncidentId && i.status !== 'RESOLVED');
    if (target) {
      mapRef.current.flyTo([target.lat, target.lon], Math.max(mapRef.current.getZoom(), 12.5), {
        duration: 0.5,
      });
    }
  }, [selectedIncidentId, incidents]);

  useEffect(() => {
    const lg = layerRef.current;
    if (!lg) return;
    lg.clearLayers();

    const changedIncidentIds = new Set(
      plan.diff_from_previous
        .filter((d) => d.incident_id && ['ADDED', 'UNIT_CHANGED', 'UNMET_ALERT'].includes(d.change_type))
        .map((d) => d.incident_id as string)
    );
    const changedUnitIds = new Set(
      plan.diff_from_previous.filter((d) => d.unit_id).map((d) => d.unit_id as string)
    );

    // 1. Dispatch Route Polylines (Pending vs Active En-Route — strictly brown/beige tones)
    const activeAllocIds = new Set(activeMissions.map((m) => m.allocation_id));
    const pendingRoutes = plan.allocations.filter((a) => !activeAllocIds.has(a.allocation_id));
    const allRoutes = [...activeMissions, ...pendingRoutes];
    const allocatedUnitIds = new Set(allRoutes.map((a) => a.unit_id));

    allRoutes.forEach((alloc) => {
      const isEnRoute = activeAllocIds.has(alloc.allocation_id);
      const isHighlighted =
        changedIncidentIds.has(alloc.incident_id) ||
        changedUnitIds.has(alloc.unit_id) ||
        selectedIncidentId === alloc.incident_id;

      if (alloc.route_coords.length >= 2) {
        L.polyline(alloc.route_coords, {
          color: isEnRoute ? '#362017' : isHighlighted ? '#9A562B' : '#7A4B36',
          weight: isEnRoute ? 3.5 : isHighlighted ? 4.5 : 3.5,
          dashArray: isEnRoute ? undefined : '7 5',
          opacity: isEnRoute ? 0.85 : 0.95,
        })
          .bindTooltip(
            `<div style="font-family:inherit;color:#2B1810;"><b>${alloc.unit_callsign}</b> → ${alloc.incident_title}<br/>${isEnRoute ? 'Active En Route' : 'Awaiting Approval'} • ~${Math.round(alloc.eta_min)} min (${alloc.distance_km.toFixed(1)} km)</div>`,
            { sticky: true }
          )
          .addTo(lg);
      }
    });

    // 2. Standby Relocation Routes (dotted warm taupe-brown)
    plan.relocations.forEach((rel) => {
      if (rel.route_coords.length >= 2) {
        L.polyline(rel.route_coords, {
          color: '#A6886E',
          weight: 2.5,
          dashArray: '4 6',
          opacity: 0.85,
        })
          .bindTooltip(
            `<b>Standby Move: ${rel.unit_callsign}</b> → ${rel.to_zone} (~${Math.round(rel.eta_min)} min)`,
            { sticky: true }
          )
          .addTo(lg);
      }
    });

    // 3. Vehicle Markers (Strictly White, Beige, and Brown)
    const stationOffsets: Record<string, number> = {};
    resources.forEach((u) => {
      const count = stationOffsets[u.station_id] || 0;
      stationOffsets[u.station_id] = count + 1;
      const lat = u.lat + (count % 3) * 0.0028 - 0.0028;
      const lon = u.lon + Math.floor(count / 3) * 0.0032 - 0.0016;

      const isAmb = u.unit_type === '108-ALS' || u.unit_type === '108-BLS';
      const isAllocated = u.status === 'DISPATCHED' || allocatedUnitIds.has(u.id);
      const isOffline = u.status === 'UNAVAILABLE';

      let bg = '#FFFDF9';
      let fg = '#362017';
      let border = '#362017';
      let radius = isAmb ? '9999px' : '4px';
      let label = isAmb ? '+' : 'F';

      if (isOffline) {
        bg = '#D9CBB9';
        fg = '#6D4C41';
        border = '#8D6E63';
        label = '×';
      } else if (isAmb && isAllocated) {
        bg = '#362017';
        fg = '#FFFDF9';
        border = '#FFFDF9';
      } else if (isAmb && !isAllocated) {
        bg = '#FFFDF9';
        fg = '#362017';
        border = '#5C3422';
      } else if (!isAmb && isAllocated) {
        bg = '#8B4D2B';
        fg = '#FFFDF9';
        border = '#FFFDF9';
      } else {
        bg = '#EADAC6';
        fg = '#4E2E20';
        border = '#6D4C41';
      }

      const icon = L.divIcon({
        className: 'custom-vehicle-dot',
        html: `<div style="background:${bg};color:${fg};font-weight:800;font-size:10px;width:19px;height:19px;border-radius:${radius};display:flex;align-items:center;justify-content:center;border:2px solid ${border};box-shadow:0 1px 4px rgba(43,24,16,0.35);">${label}</div>`,
        iconSize: [19, 19],
        iconAnchor: [9, 9],
      });

      const statusLabel = isOffline
        ? 'Offline / Unavailable'
        : u.status === 'DISPATCHED'
        ? 'En Route (Dispatched)'
        : isAllocated
        ? 'Recommended for Dispatch'
        : 'Standby Available';

      L.marker([lat, lon], { icon })
        .bindTooltip(`<b>${u.callsign}</b> (${u.unit_type}) • ${statusLabel}`, { direction: 'top' })
        .bindPopup(
          `<div style="color:#2B1810;font-size:12px;">
            <b>${u.callsign}</b> (${u.unit_type})<br/>
            ${u.station_name}<br/>
            Status: <b>${statusLabel}</b><br/>
            Capacity: ${u.capacity} • Max Radius: ${u.max_travel_km} km
          </div>`
        )
        .addTo(lg);
    });

    // 4. Incident Pins (Strictly Brown / Beige / White)
    incidents
      .filter((i) => i.status !== 'RESOLVED')
      .forEach((inc) => {
        const isChanged = changedIncidentIds.has(inc.id);
        const isSelected = selectedIncidentId === inc.id;
        const isDispatched = inc.status === 'DISPATCHED';
        const bg = isDispatched ? '#7A543E' : '#2B1810';
        const ring = isChanged
          ? '0 0 0 4px #C89B6E'
          : isSelected
          ? '0 0 0 3px #A86438'
          : '0 2px 6px rgba(43,24,16,0.45)';

        const icon = L.divIcon({
          className: 'custom-inc-marker',
          html: `<div style="background:${bg};color:#FFFDF9;font-weight:800;font-size:11px;width:27px;height:27px;border-radius:9999px;display:flex;align-items:center;justify-content:center;border:2px solid #FFFDF9;box-shadow:${ring}">#${inc.urgency_rank}</div>`,
          iconSize: [27, 27],
          iconAnchor: [13, 13],
        });

        const marker = L.marker([inc.lat, inc.lon], { icon }).addTo(lg);
        marker.on('click', () => onSelectIncident(inc.id));
        marker.bindPopup(
          `<div style="color:#2B1810;font-size:12px;max-width:250px;">
            <b>#${inc.urgency_rank} ${inc.title}</b><br/>
            ${inc.district} • ${inc.zone}<br/>
            Status: <b>${isDispatched ? 'En Route' : 'Awaiting Approval'}</b>
          </div>`
        );
      });
  }, [incidents, resources, plan, activeMissions, selectedIncidentId, onSelectIncident]);

  return (
    <div className="overflow-hidden rounded-2xl border border-[#CBB59D] bg-[#FFFDF9] shadow-sm">
      <div className="relative h-[515px] w-full">
        <div ref={containerRef} className="h-full w-full" />
        <button
          type="button"
          onClick={() => mapRef.current?.fitBounds(CORRIDOR_DEFAULT_BOUNDS, { padding: [20, 20] })}
          className="absolute right-3 top-3 z-[400] flex items-center gap-1.5 rounded-xl border border-[#CBB59D] bg-[#FFFDF9]/95 px-3 py-1.5 text-xs font-semibold text-[#362017] shadow-sm hover:bg-[#FAF3E8]"
          title="Reset view to Visakhapatnam & Vizianagaram districts"
        >
          <LocateFixed className="h-3.5 w-3.5 text-[#7A4B36]" />
          Reset District View
        </button>
      </div>
      {/* Clean Beige/Brown Map Legend Footer outside the map canvas */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#E5D5C0] bg-[#FAF3E8] px-4 py-2.5 text-[11px] font-semibold text-[#4E2E20]">
        <div className="flex flex-wrap items-center gap-4">
          <span className="flex items-center gap-1.5">
            <span className="h-3 w-3 rounded-full border-2 border-[#5C3422] bg-[#FFFDF9]" />
            Standby Ambulance
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-3 w-3 rounded-full border border-[#FFFDF9] bg-[#362017]" />
            Dispatched Ambulance
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-3 w-3 rounded-sm border border-[#6D4C41] bg-[#EADAC6]" />
            Standby Fire / Hazmat
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-3 w-3 rounded-sm border border-[#FFFDF9] bg-[#8B4D2B]" />
            Dispatched Fire / Hazmat
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-3 w-3 rounded-full border border-[#FFFDF9] bg-[#2B1810]" />
            Active Incident
          </span>
        </div>
        <span className="text-[11px] font-medium text-[#795548]">
          Visakhapatnam &amp; Vizianagaram Road Network
        </span>
      </div>
    </div>
  );
};
