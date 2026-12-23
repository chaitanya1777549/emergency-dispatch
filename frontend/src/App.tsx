import React, { useEffect, useState } from 'react';
import {
  ExternalLink,
  LogOut,
  Map as MapIcon,
  RefreshCw,
  Shield,
  Sliders,
  Truck,
} from 'lucide-react';
import {
  api,
  clearAuthSession,
  getApiOrigin,
  getAuthToken,
  getAuthUser,
  getWsUrl,
  registerUnauthorizedHandler,
  setApiOrigin,
} from './api/client';
import { CommanderLogin } from './components/CommanderLogin';
import { DispatchApproval } from './components/DispatchApproval';
import { FleetResearchView } from './components/FleetResearchView';
import { IntakePortal } from './components/IntakePortal';
import { MobileSosApp } from './components/MobileSosApp';
import { TacticalMap } from './components/TacticalMap';
import { WeightsPanel } from './components/WeightsPanel';
import { IncidentQueue } from './components/IncidentQueue';
import { AppStateResponse, CommanderUser, ScenarioMeta, UnitStatus, UrgencyWeights } from './types';

export function App() {
  const [authToken, setAuthToken] = useState<string>(() => getAuthToken());
  const [authUser, setAuthUser] = useState<CommanderUser | null>(() => getAuthUser());
  const [state, setState] = useState<AppStateResponse | null>(null);
  const [scenarios, setScenarios] = useState<ScenarioMeta[]>([]);
  const [screen, setScreen] = useState<'command' | 'intake' | 'sos'>(() => {
    if (window.location.pathname.includes('sos')) return 'sos';
    if (window.location.pathname.includes('intake')) return 'intake';
    return 'command';
  });
  const [activeTab, setActiveTab] = useState<'command' | 'fleet' | 'weights'>('command');
  const [selectedIncidentId, setSelectedIncidentId] = useState<string | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [backendInput, setBackendInput] = useState<string>(() => getApiOrigin());

  const handleLogout = () => {
    clearAuthSession();
    setAuthToken('');
    setAuthUser(null);
    setState(null);
    setScenarios([]);
    setWsConnected(false);
    setError(null);
  };

  useEffect(() => {
    registerUnauthorizedHandler(() => {
      setAuthToken('');
      setAuthUser(null);
      setState(null);
      setWsConnected(false);
    });
  }, []);

  const loadInitial = async () => {
    try {
      const [sc, st] = await Promise.all([api.getScenarios(), api.getState()]);
      setScenarios(sc);
      setState(st);
      setError(null);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Failed to connect to FastAPI backend');
    }
  };

  useEffect(() => {
    if (!authToken) {
      setWsConnected(false);
      return;
    }

    loadInitial();

    const wsUrl = getWsUrl();
    let ws: WebSocket | null = null;
    let closed = false;

    const connectWs = () => {
      if (closed) return;
      try {
        ws = new WebSocket(wsUrl);
        ws.onopen = () => setWsConnected(true);
        ws.onclose = () => {
          setWsConnected(false);
          if (!closed) setTimeout(connectWs, 2500);
        };
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data);
            if (msg.type === 'STATE_UPDATE' && msg.data) {
              setState(msg.data);
            }
          } catch {
            // ignore
          }
        };
      } catch {
        setWsConnected(false);
      }
    };
    connectWs();

    return () => {
      closed = true;
      ws?.close();
    };
  }, [authToken]);

  const switchScreen = (next: 'command' | 'intake' | 'sos') => {
    setScreen(next);
    const path = next === 'sos' ? '/sos' : next === 'intake' ? '/intake' : '/';
    window.history.replaceState(null, '', path);
  };

  const runAction = async (fn: () => Promise<AppStateResponse>): Promise<boolean> => {
    setBusy(true);
    setError(null);
    try {
      const next = await fn();
      setState(next);
      return true;
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Action failed');
      return false;
    } finally {
      setBusy(false);
    }
  };

  if (screen === 'sos') {
    return (
      <MobileSosApp
        state={state}
        wsConnected={wsConnected}
        onStateSynced={setState}
        onOpenCommand={() => switchScreen('command')}
      />
    );
  }

  if (!authToken) {
    return (
      <CommanderLogin
        onAuthenticated={(token, user) => {
          setAuthToken(token);
          setAuthUser(user);
          setError(null);
        }}
        onSwitchToSos={() => switchScreen('sos')}
      />
    );
  }

  if (!state) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center bg-[#EDE1D1] p-6 text-[#362017]">
        {error ? (
          <div className="max-w-md rounded-2xl border border-[#C9B399] bg-[#FFFDF9] p-6 text-center shadow-sm">
            <h1 className="text-base font-bold text-[#362017]">Rakshak-108 Connection Needed</h1>
            <p className="mt-2 text-xs text-[#5D4037]">{error}</p>
            <div className="mt-4 text-left">
              <label className="text-[11px] font-bold text-[#4E2E20]">
                FastAPI Backend URL (leave blank for same-origin, or paste Render/Cloudflare HTTPS URL):
              </label>
              <input
                type="text"
                value={backendInput}
                onChange={(e) => setBackendInput(e.target.value)}
                placeholder="https://ap108-emergency-backend.onrender.com"
                className="mt-1 w-full rounded-lg border border-[#C9B399] bg-[#FAF3E8] px-3 py-1.5 text-xs text-[#2B1810]"
              />
            </div>
            <div className="mt-4 flex justify-center gap-2">
              <button
                onClick={() => {
                  setApiOrigin(backendInput);
                  window.location.reload();
                }}
                className="rounded-xl bg-[#4E2E20] px-4 py-2 text-xs font-semibold text-white"
              >
                Connect &amp; Reload
              </button>
              <button
                onClick={handleLogout}
                className="rounded-xl border border-[#C9B399] bg-[#FAF3E8] px-4 py-2 text-xs font-semibold text-[#4E2E20]"
              >
                Sign Out
              </button>
            </div>
          </div>
        ) : (
          <div className="text-sm font-semibold text-[#4E2E20]">
            Loading Rakshak-108 Emergency Command Center...
          </div>
        )}
      </div>
    );
  }

  const activeMissions = state.active_missions || [];
  const pendingAllocations = state.plan.allocations.filter(
    (a) => a.approval_status === 'PENDING_HUMAN' || a.approval_status === 'HELD'
  );
  const allocatedUnitIds = new Set([
    ...pendingAllocations.map((a) => a.unit_id),
    ...activeMissions.map((m) => m.unit_id),
  ]);

  const ambulances = state.resources.filter(
    (r) => r.unit_type === '108-ALS' || r.unit_type === '108-BLS'
  );
  const availableAmbulances = ambulances.filter(
    (r) => r.status === 'AVAILABLE' && !allocatedUnitIds.has(r.id)
  ).length;
  const allocatedTotal = activeMissions.length + pendingAllocations.length;
  const activeIncidentsCount = state.incidents.filter((i) => i.status !== 'RESOLVED').length;

  return (
    <div className="min-h-screen bg-[#F3EAE0] text-[#2B1810]">
      {/* Rich Espresso Brown Executive Header */}
      <header className="border-b-2 border-[#5C3422] bg-[#2B1810] px-6 py-3.5 text-[#FAF4EC] shadow-md">
        <div className="mx-auto flex max-w-[1540px] flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-[#7A4B36] bg-[#4A2C20] text-[#EBD7BE]">
              <Shield className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2.5">
                <h1 className="text-base font-bold tracking-tight text-[#FFFDF9]">
                  Rakshak-108 Command Center
                </h1>
                <span className="rounded-full border border-[#7A4B36] bg-[#4A2C20] px-2.5 py-0.5 text-[11px] font-medium text-[#EBD7BE]">
                  Visakhapatnam &amp; Vizianagaram
                </span>
                <span
                  className={`flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-bold ${
                    wsConnected
                      ? 'border-[#8B5A3C] bg-[#4A2C20] text-[#FFFDF9]'
                      : 'border-[#7A4B36] bg-[#362017] text-[#D5BEA4]'
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      wsConnected ? 'animate-pulse bg-[#FFFDF9]' : 'bg-[#C89B6E]'
                    }`}
                  />
                  {wsConnected ? 'LIVE' : 'SYNC'}
                </span>
              </div>
              <p className="text-xs text-[#D5BEA4]">
                Real-Time Road Network ({state.osm_nodes.toLocaleString()} nodes) • Human-in-the-Loop Resource Allocation
              </p>
            </div>
          </div>

          {screen === 'command' && (
            <nav className="flex gap-1 rounded-xl border border-[#5C3422] bg-[#1F110B] p-1">
              <button
                type="button"
                onClick={() => setActiveTab('command')}
                className={`flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                  activeTab === 'command'
                    ? 'bg-[#8B4D2B] text-[#FFFDF9] shadow-sm'
                    : 'text-[#D5BEA4] hover:text-[#FFFDF9]'
                }`}
              >
                <MapIcon className="h-3.5 w-3.5" /> Live Map &amp; Dispatch
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('fleet')}
                className={`flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                  activeTab === 'fleet'
                    ? 'bg-[#8B4D2B] text-[#FFFDF9] shadow-sm'
                    : 'text-[#D5BEA4] hover:text-[#FFFDF9]'
                }`}
              >
                <Truck className="h-3.5 w-3.5" /> Fleet &amp; Incidents
              </button>
              <button
                type="button"
                onClick={() => setActiveTab('weights')}
                className={`flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                  activeTab === 'weights'
                    ? 'bg-[#8B4D2B] text-[#FFFDF9] shadow-sm'
                    : 'text-[#D5BEA4] hover:text-[#FFFDF9]'
                }`}
              >
                <Sliders className="h-3.5 w-3.5" /> Weights
              </button>
            </nav>
          )}

          <div className="flex flex-wrap items-center gap-2">
            {screen === 'command' && (
              <>
                <select
                  value={state.scenario_id}
                  disabled={busy}
                  onChange={(e) => runAction(() => api.loadScenario(e.target.value))}
                  className="max-w-[215px] rounded-xl border border-[#7A4B36] bg-[#4A2C20] px-3 py-1.5 text-xs font-medium text-[#FAF4EC]"
                >
                  {scenarios.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => runAction(() => api.loadScenario(state.scenario_id))}
                  className="rounded-xl border border-[#7A4B36] bg-[#4A2C20] p-2 text-[#EBD7BE] hover:bg-[#5C3422]"
                  title="Reset Scenario"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${busy ? 'animate-spin' : ''}`} />
                </button>
              </>
            )}

            <button
              type="button"
              onClick={() => switchScreen(screen === 'command' ? 'intake' : 'command')}
              className="rounded-xl bg-[#A86438] px-4 py-1.5 text-xs font-bold text-[#FFFDF9] shadow-sm hover:bg-[#8B4D2B]"
            >
              {screen === 'command' ? '+ Mobile SOS / Intake' : '← Control Room'}
            </button>
            <a
              href="/intake"
              target="_blank"
              rel="noreferrer"
              className="rounded-xl border border-[#7A4B36] bg-[#4A2C20] p-2 text-[#EBD7BE] hover:bg-[#5C3422]"
              title="Open Intake Screen in separate browser window"
            >
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
            {authUser && (
              <div className="flex items-center gap-1.5 rounded-xl border border-[#7A4B36] bg-[#1F110B] px-2.5 py-1 text-[11px] text-[#EBD7BE]">
                <span className="hidden sm:inline">{authUser.email}</span>
                <button
                  type="button"
                  onClick={handleLogout}
                  title="Sign out of Rakshak-108 Command Center"
                  className="inline-flex items-center gap-1 rounded-lg bg-[#4A2C20] px-2 py-0.5 text-[11px] font-semibold text-[#FFFDF9] hover:bg-[#5C3422]"
                >
                  <LogOut className="h-3 w-3" /> Sign Out
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      {error && (
        <div className="mx-auto mt-3 max-w-[1540px] px-6">
          <div className="rounded-xl border border-[#7A4B36] bg-[#FAF3E8] px-4 py-2.5 text-xs font-medium text-[#362017]">
            {error}
          </div>
        </div>
      )}

      {screen === 'intake' ? (
        <IntakePortal
          resources={state.resources}
          onStateSynced={setState}
          onSwitchToCommand={() => switchScreen('command')}
          onSwitchToSos={() => switchScreen('sos')}
        />
      ) : (
        <main className="mx-auto max-w-[1540px] space-y-5 p-6">
          {activeTab === 'command' && (
            <>
              {/* Strictly White, Beige & Brown Summary Strip */}
              <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                <div className="rounded-2xl border border-[#CBB59D] border-t-4 border-t-[#362017] bg-[#FFFDF9] px-4 py-3 shadow-sm">
                  <div className="text-[11px] font-bold uppercase tracking-wide text-[#795548]">
                    Standby Ambulances
                  </div>
                  <div className="mt-1 flex items-baseline justify-between">
                    <span className="text-2xl font-bold text-[#2B1810]">
                      {availableAmbulances} / {ambulances.length}
                    </span>
                    <span className="text-xs text-[#6D4C41]">108-ALS &amp; BLS ready</span>
                  </div>
                </div>

                <div className="rounded-2xl border border-[#CBB59D] border-t-4 border-t-[#5C3422] bg-[#FFFDF9] px-4 py-3 shadow-sm">
                  <div className="text-[11px] font-bold uppercase tracking-wide text-[#795548]">
                    Allocated Resources
                  </div>
                  <div className="mt-1 flex items-baseline justify-between">
                    <span className="text-2xl font-bold text-[#362017]">{allocatedTotal}</span>
                    <span className="text-xs text-[#6D4C41]">
                      {activeMissions.length} en route • {pendingAllocations.length} pending
                    </span>
                  </div>
                </div>

                <div className="rounded-2xl border border-[#CBB59D] border-t-4 border-t-[#8B4D2B] bg-[#FFFDF9] px-4 py-3 shadow-sm">
                  <div className="text-[11px] font-bold uppercase tracking-wide text-[#795548]">
                    Active Incidents
                  </div>
                  <div className="mt-1 flex items-baseline justify-between">
                    <span className="text-2xl font-bold text-[#4E2E20]">{activeIncidentsCount}</span>
                    <span className="text-xs text-[#6D4C41]">Vizag &amp; Vizianagaram</span>
                  </div>
                </div>

                <div className="rounded-2xl border border-[#CBB59D] border-t-4 border-t-[#B07A4F] bg-[#FFFDF9] px-4 py-3 shadow-sm">
                  <div className="flex items-center justify-between text-[11px] font-bold uppercase tracking-wide text-[#795548]">
                    <span>District Coverage</span>
                    <span className="text-[11px] font-semibold text-[#8B4D2B]">
                      {state.plan.total_pipeline_ms.toFixed(0)} ms
                    </span>
                  </div>
                  <div className="mt-1 flex items-baseline justify-between">
                    <span className="text-2xl font-bold text-[#2B1810]">
                      {state.plan.coverage_score}%
                    </span>
                    <span className="text-xs font-medium text-[#6D4C41]">
                      zones protected
                    </span>
                  </div>
                </div>
              </div>

              {/* Main 2-Column Executive Layout */}
              <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
                <div className="lg:col-span-7">
                  <TacticalMap
                    incidents={state.incidents}
                    resources={state.resources}
                    plan={state.plan}
                    activeMissions={activeMissions}
                    selectedIncidentId={selectedIncidentId}
                    onSelectIncident={setSelectedIncidentId}
                  />
                </div>

                <div className="max-h-[565px] overflow-y-auto pr-1 lg:col-span-5">
                  <DispatchApproval
                    plan={state.plan}
                    incidents={state.incidents}
                    activeMissions={activeMissions}
                    resources={state.resources}
                    busy={busy}
                    onResolveIncident={(id) => runAction(() => api.resolveIncident(id))}
                    onIncidentDecision={(incId, payload) =>
                      runAction(() => api.humanIncidentDecision(incId, payload))
                    }
                    onDecision={(allocId, payload) =>
                      runAction(() => api.humanDecision(allocId, payload))
                    }
                    onSplitReport={(incId, repId) =>
                      runAction(() => api.splitFusedReport(incId, repId))
                    }
                  />
                </div>
              </div>
            </>
          )}

          {activeTab === 'fleet' && (
            <FleetResearchView
              incidents={state.incidents}
              resources={state.resources}
              auditLog={state.audit_log}
              selectedIncidentId={selectedIncidentId}
              onSelectIncident={setSelectedIncidentId}
              onResolveIncident={(id) => runAction(() => api.resolveIncident(id))}
              onSplitReport={(incId, repId) =>
                runAction(() => api.splitFusedReport(incId, repId))
              }
              onToggleResource={(uid: string, status: UnitStatus, reason?: string) =>
                runAction(() => api.toggleResource(uid, status, reason))
              }
              busy={busy}
            />
          )}

          {activeTab === 'weights' && (
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
              <div className="lg:col-span-5">
                <WeightsPanel
                  weights={state.weights}
                  normalizedWeights={state.normalized_weights}
                  weightDocs={state.weight_docs}
                  busy={busy}
                  onApplyWeights={(w: UrgencyWeights) => runAction(() => api.updateWeights(w))}
                />
              </div>
              <div className="lg:col-span-7">
                <IncidentQueue
                  incidents={state.incidents}
                  selectedIncidentId={selectedIncidentId}
                  onSelectIncident={setSelectedIncidentId}
                  onResolveIncident={(id) => runAction(() => api.resolveIncident(id))}
                  onSplitReport={(incId, repId) =>
                    runAction(() => api.splitFusedReport(incId, repId))
                  }
                />
              </div>
            </div>
          )}
        </main>
      )}
    </div>
  );
}

export default App;
