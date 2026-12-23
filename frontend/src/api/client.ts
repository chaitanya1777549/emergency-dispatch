import {
  AppStateResponse,
  AuthResponse,
  CommanderUser,
  ScenarioMeta,
  SosTrackResponse,
  UnitStatus,
  UrgencyWeights,
} from '../types';

const BACKEND_STORAGE_KEY = 'ap108_backend_url';
const AUTH_TOKEN_KEY = 'rakshak108_auth_token';
const AUTH_USER_KEY = 'rakshak108_auth_user';

let onUnauthorizedCallback: (() => void) | null = null;

export function registerUnauthorizedHandler(cb: () => void): void {
  onUnauthorizedCallback = cb;
}

export function getAuthToken(): string {
  if (typeof window === 'undefined') return '';
  return window.localStorage.getItem(AUTH_TOKEN_KEY) || '';
}

export function getAuthUser(): CommanderUser | null {
  if (typeof window === 'undefined') return null;
  try {
    const raw = window.localStorage.getItem(AUTH_USER_KEY);
    return raw ? (JSON.parse(raw) as CommanderUser) : null;
  } catch {
    return null;
  }
}

export function setAuthSession(token: string, user: CommanderUser): void {
  if (typeof window === 'undefined') return;
  window.localStorage.setItem(AUTH_TOKEN_KEY, token);
  window.localStorage.setItem(AUTH_USER_KEY, JSON.stringify(user));
}

export function clearAuthSession(): void {
  if (typeof window === 'undefined') return;
  window.localStorage.removeItem(AUTH_TOKEN_KEY);
  window.localStorage.removeItem(AUTH_USER_KEY);
}

export function getApiOrigin(): string {
  const fromStorage =
    typeof window !== 'undefined' ? window.localStorage.getItem(BACKEND_STORAGE_KEY) || '' : '';
  const fromEnv = (import.meta as unknown as { env?: Record<string, string> }).env?.VITE_API_BASE_URL || '';
  return (fromStorage || fromEnv).trim().replace(/\/+$/, '');
}

export function setApiOrigin(url: string): void {
  if (typeof window === 'undefined') return;
  const cleaned = url.trim().replace(/\/+$/, '');
  if (cleaned) {
    window.localStorage.setItem(BACKEND_STORAGE_KEY, cleaned);
  } else {
    window.localStorage.removeItem(BACKEND_STORAGE_KEY);
  }
}

export function getWsUrl(): string {
  const origin = getApiOrigin();
  const token = getAuthToken();
  const qs = token ? `?token=${encodeURIComponent(token)}` : '';
  if (origin) {
    const wsProto = origin.startsWith('https://') ? 'wss://' : 'ws://';
    return `${origin.replace(/^https?:\/\//, wsProto)}/ws/live${qs}`;
  }
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/ws/live${qs}`;
}

export function resolveApiUrl(path: string): string {
  if (!path) return path;
  let full = path.startsWith('http://') || path.startsWith('https://') ? path : `${getApiOrigin()}${path}`;
  if (full.includes('/api/audio/')) {
    const token = getAuthToken();
    if (token && !full.includes('token=')) {
      const sep = full.includes('?') ? '&' : '?';
      full = `${full}${sep}token=${encodeURIComponent(token)}`;
    }
  }
  return full;
}

function apiUrl(subpath: string): string {
  return `${getApiOrigin()}/api${subpath}`;
}

function authHeaders(extra?: Record<string, string>): Record<string, string> {
  const token = getAuthToken();
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  };
}

async function parseErrorDetail(res: Response): Promise<string> {
  const text = await res.text();
  if (!text) return `HTTP ${res.status}`;
  try {
    const parsed = JSON.parse(text) as { detail?: string };
    return parsed.detail || text;
  } catch {
    return text;
  }
}

async function jsonFetch<T>(url: string, init?: RequestInit, skipUnauthorizedHook = false): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...authHeaders(init?.headers as Record<string, string> | undefined),
    },
  });
  if (res.status === 401 && !skipUnauthorizedHook) {
    clearAuthSession();
    onUnauthorizedCallback?.();
  }
  if (!res.ok) {
    throw new Error(await parseErrorDetail(res));
  }
  return res.json();
}

export const api = {
  login: (email: string, password: string) =>
    jsonFetch<AuthResponse>(
      apiUrl('/auth/login'),
      { method: 'POST', body: JSON.stringify({ email, password }) },
      true
    ),
  register: (payload: { name: string; email: string; password: string; security_code: string }) =>
    jsonFetch<AuthResponse>(
      apiUrl('/auth/register'),
      { method: 'POST', body: JSON.stringify(payload) },
      true
    ),
  getMe: () => jsonFetch<CommanderUser>(apiUrl('/auth/me')),
  getHealth: () => jsonFetch<{ status: string; app_name?: string }>(apiUrl('/health'), undefined, true),
  trackSos: (incidentId: string) =>
    jsonFetch<SosTrackResponse>(apiUrl(`/sos/track/${encodeURIComponent(incidentId)}`), undefined, true),
  getNetworkInfo: () => jsonFetch<{ lan_ip: string }>(apiUrl('/network/info')),
  getScenarios: () => jsonFetch<ScenarioMeta[]>(apiUrl('/scenarios')),
  getState: () => jsonFetch<AppStateResponse>(apiUrl('/state')),
  loadScenario: (id: string) =>
    jsonFetch<AppStateResponse>(apiUrl(`/scenarios/${id}/load`), { method: 'POST' }),
  updateWeights: (weights: UrgencyWeights) =>
    jsonFetch<AppStateResponse>(apiUrl('/weights'), {
      method: 'PUT',
      body: JSON.stringify(weights),
    }),
  switchMode: (solver_mode: 'CPSAT' | 'GREEDY') =>
    jsonFetch<AppStateResponse>(apiUrl('/plan/mode'), {
      method: 'POST',
      body: JSON.stringify({ solver_mode }),
    }),
  addIncident: (payload: {
    title: string;
    incident_type: string;
    address: string;
    lat?: number;
    lon?: number;
    people_affected: number;
    vulnerable_site: boolean;
    wait_minutes: number;
    escalation_risk: number;
    report_count: number;
  }) =>
    jsonFetch<AppStateResponse>(apiUrl('/incidents'), {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  fuseReports: (
    reports: Array<{
      report_id: string;
      caller_text: string;
      incident_type_hint?: string;
      location_phrase?: string;
      lat?: number;
      lon?: number;
      timestamp_iso: string;
      people_affected: number;
      vulnerable_site: boolean;
      escalation_risk: number;
      source_channel?: string;
    }>
  ) =>
    jsonFetch<AppStateResponse>(apiUrl('/reports/fuse'), {
      method: 'POST',
      body: JSON.stringify(reports),
    }),
  uploadAudioBatch: async (
    files: File[],
    opts?: {
      callerLat?: number;
      callerLon?: number;
      deviceId?: string;
      sourceChannel?: 'AUDIO_WHISPER' | 'LIVE_MIC' | 'MOBILE_SOS';
    }
  ): Promise<AppStateResponse> => {
    const fd = new FormData();
    files.forEach((f) => fd.append('files', f));
    if (opts?.callerLat !== undefined) fd.append('caller_lat', String(opts.callerLat));
    if (opts?.callerLon !== undefined) fd.append('caller_lon', String(opts.callerLon));
    if (opts?.deviceId) fd.append('device_id', opts.deviceId);
    fd.append('source_channel', opts?.sourceChannel || 'AUDIO_WHISPER');
    const res = await fetch(apiUrl('/intake/audio'), {
      method: 'POST',
      headers: authHeaders(),
      body: fd,
    });
    if (!res.ok) throw new Error(await parseErrorDetail(res));
    return res.json();
  },
  sendRawSignal: (payload: {
    raw_text: string;
    lat?: number;
    lon?: number;
    device_id?: string;
    source_channel?: 'MOBILE_SOS' | 'TEXT_FORM';
  }) =>
    jsonFetch<AppStateResponse>(apiUrl('/intake/signal'), {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  uploadDataset: async (file: File): Promise<AppStateResponse> => {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch(apiUrl('/intake/upload'), {
      method: 'POST',
      headers: authHeaders(),
      body: fd,
    });
    if (res.status === 401) {
      clearAuthSession();
      onUnauthorizedCallback?.();
    }
    if (!res.ok) throw new Error(await parseErrorDetail(res));
    return res.json();
  },
  splitFusedReport: (incidentId: string, reportId: string) =>
    jsonFetch<AppStateResponse>(
      apiUrl(`/incidents/${encodeURIComponent(incidentId)}/split/${encodeURIComponent(reportId)}`),
      { method: 'POST' }
    ),
  resolveIncident: (id: string) =>
    jsonFetch<AppStateResponse>(apiUrl(`/incidents/${encodeURIComponent(id)}/resolve`), {
      method: 'PATCH',
    }),
  toggleResource: (unitId: string, status: UnitStatus, reason?: string) =>
    jsonFetch<AppStateResponse>(apiUrl(`/resources/${encodeURIComponent(unitId)}`), {
      method: 'PATCH',
      body: JSON.stringify({ status, reason }),
    }),
  humanIncidentDecision: (
    incidentId: string,
    payload: {
      decision: 'APPROVE' | 'HOLD';
      dispatcher_name: string;
      note?: string;
    }
  ) =>
    jsonFetch<AppStateResponse>(apiUrl(`/incidents/${encodeURIComponent(incidentId)}/decision`), {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  humanDecision: (
    allocationId: string,
    payload: {
      decision: 'APPROVE' | 'OVERRIDE' | 'HOLD';
      dispatcher_name: string;
      override_unit_id?: string;
      note?: string;
    }
  ) =>
    jsonFetch<AppStateResponse>(apiUrl(`/allocations/${encodeURIComponent(allocationId)}/decision`), {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};
