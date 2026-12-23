import React, { useEffect, useRef, useState } from 'react';
import {
  CheckCircle2,
  Clock,
  Download,
  MapPin,
  Mic,
  RotateCcw,
  Send,
  Shield,
  Square,
  Upload,
} from 'lucide-react';
import { api } from '../api/client';
import { AppStateResponse, SosTrackResponse } from '../types';

interface Props {
  state?: AppStateResponse | null;
  wsConnected?: boolean;
  onStateSynced?: (next: AppStateResponse) => void;
  onOpenCommand?: () => void;
}

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

export const MobileSosApp: React.FC<Props> = ({
  state,
  wsConnected,
  onStateSynced,
  onOpenCommand,
}) => {
  const [deviceId] = useState<string>(() => {
    const key = 'ap108_sos_device_id';
    const existing = localStorage.getItem(key);
    if (existing) return existing;
    const created = `MOB-${Math.random().toString(36).slice(2, 8).toUpperCase()}`;
    localStorage.setItem(key, created);
    return created;
  });

  const [gps, setGps] = useState<{ lat: number; lon: number } | null>(null);
  const [gpsState, setGpsState] = useState<'acquiring' | 'locked' | 'unavailable'>('acquiring');
  const [recording, setRecording] = useState(false);
  const [recSeconds, setRecSeconds] = useState(0);
  const [recordedFile, setRecordedFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [trackedIncidentId, setTrackedIncidentId] = useState<string | null>(null);
  const [tracking, setTracking] = useState<SosTrackResponse | null>(null);
  const [backendReady, setBackendReady] = useState<boolean>(Boolean(wsConnected));
  const [receiptTranscript, setReceiptTranscript] = useState<string | null>(null);
  const [elapsedMs, setElapsedMs] = useState<number | null>(null);
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [isStandalone, setIsStandalone] = useState(false);

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    api
      .getHealth()
      .then(() => setBackendReady(true))
      .catch(() => setBackendReady(false));
  }, []);

  useEffect(() => {
    if (!trackedIncidentId) return;
    let active = true;
    const poll = () => {
      api
        .trackSos(trackedIncidentId)
        .then((res) => {
          if (active) setTracking(res);
        })
        .catch(() => {
          // ignore transient drops
        });
    };
    const id = window.setInterval(poll, 3000);
    return () => {
      active = false;
      window.clearInterval(id);
    };
  }, [trackedIncidentId]);

  useEffect(() => {
    setIsStandalone(window.matchMedia('(display-mode: standalone)').matches);
    const onBeforeInstall = (e: Event) => {
      e.preventDefault();
      setInstallPrompt(e as BeforeInstallPromptEvent);
    };
    window.addEventListener('beforeinstallprompt', onBeforeInstall);

    if ('geolocation' in navigator) {
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          setGps({ lat: pos.coords.latitude, lon: pos.coords.longitude });
          setGpsState('locked');
        },
        () => setGpsState('unavailable'),
        { enableHighAccuracy: true, timeout: 6000 }
      );
    } else {
      setGpsState('unavailable');
    }

    return () => {
      window.removeEventListener('beforeinstallprompt', onBeforeInstall);
      if (timerRef.current) window.clearInterval(timerRef.current);
    };
  }, []);

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  const startRecording = async () => {
    setErr(null);
    setRecordedFile(null);
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      setPreviewUrl(null);
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setErr('Live browser microphone needs HTTPS or localhost. Use "Record / Pick Audio" below.');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg'].find((m) =>
        MediaRecorder.isTypeSupported(m)
      );
      const mr = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      chunksRef.current = [];
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      mr.onstop = () => {
        const type = mr.mimeType || 'audio/webm';
        const ext = type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm';
        const blob = new Blob(chunksRef.current, { type });
        const file = new File([blob], `sos_voice_${Date.now()}.${ext}`, { type });
        setRecordedFile(file);
        setPreviewUrl(URL.createObjectURL(blob));
        stream.getTracks().forEach((t) => t.stop());
      };
      mr.start();
      mediaRecorderRef.current = mr;
      setRecording(true);
      setRecSeconds(0);
      timerRef.current = window.setInterval(() => setRecSeconds((s) => s + 1), 1000);
    } catch {
      setErr('Microphone permission denied. Allow mic access or use "Record / Pick Audio" below.');
    }
  };

  const stopRecording = () => {
    if (timerRef.current) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (mediaRecorderRef.current && recording) {
      mediaRecorderRef.current.stop();
      setRecording(false);
    }
  };

  const sendVoiceFile = async (fileToSend: File) => {
    setSending(true);
    setErr(null);
    const t0 = performance.now();
    try {
      const next = await api.uploadAudioBatch([fileToSend], {
        callerLat: gps?.lat,
        callerLon: gps?.lon,
        deviceId,
        sourceChannel: 'MOBILE_SOS',
      });
      setElapsedMs(Math.round(performance.now() - t0));
      setBackendReady(true);
      if (next && Array.isArray(next.incidents)) {
        onStateSynced?.(next);
      }
      if (next.intake_receipt) {
        setTrackedIncidentId(next.intake_receipt.incident_id);
        setReceiptTranscript(next.intake_receipt.transcript);
      }
      if (next.tracking) {
        setTracking(next.tracking);
      }
      setRecordedFile(null);
      if (previewUrl) {
        URL.revokeObjectURL(previewUrl);
        setPreviewUrl(null);
      }
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Failed to send emergency voice message');
    } finally {
      setSending(false);
    }
  };

  const handleNativeAudioPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (f) {
      sendVoiceFile(f);
    }
  };

  const trackedIncident =
    trackedIncidentId && state
      ? state.incidents.find((i) => i.id === trackedIncidentId) || null
      : null;
  const activeDispatches =
    state && trackedIncidentId
      ? (state.active_missions || []).filter((m) => m.incident_id === trackedIncidentId)
      : tracking?.stage === 'DISPATCHED'
      ? tracking.assigned_units
      : [];
  const pendingAllocations =
    state && trackedIncidentId
      ? state.plan.allocations.filter((a) => a.incident_id === trackedIncidentId)
      : tracking?.stage === 'AWAITING_COMMANDER'
      ? tracking.assigned_units
      : [];
  const displayTitle = trackedIncident?.title || tracking?.title || '';
  const displayZone = trackedIncident
    ? `${trackedIncident.zone} (${trackedIncident.district})`
    : tracking?.zone || '';
  const displayVuln = trackedIncident?.vulnerable_reason || tracking?.vulnerable_reason || null;
  const displayStatus = trackedIncident?.status || tracking?.status || '';
  const isConnected = Boolean(wsConnected || backendReady);

  const fmtTime = (sec: number) =>
    `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;

  return (
    <div className="min-h-screen bg-[#F3EAE0] px-4 py-5 text-[#2B1810]">
      <div className="mx-auto max-w-md space-y-4">
        {/* Compact Mobile Emergency Header */}
        <div className="flex items-center justify-between rounded-2xl border border-[#5C3422] bg-[#2B1810] px-4 py-3.5 text-[#FFFDF9] shadow-md">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl border border-[#7A4B36] bg-[#4A2C20]">
              <Shield className="h-4 w-4 text-[#E6C9A8]" />
            </div>
            <div>
              <div className="text-sm font-bold">Rakshak-108 SOS</div>
              <div className="text-[11px] text-[#D5BEA4]">
                Visakhapatnam &amp; Vizianagaram
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <span className="flex items-center gap-1 rounded-full border border-[#7A4B36] bg-[#362017] px-2.5 py-0.5 text-[10px] font-bold">
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  isConnected ? 'animate-pulse bg-[#FFFDF9]' : 'bg-[#C89B6E]'
                }`}
              />
              {wsConnected ? 'LIVE' : isConnected ? 'ONLINE' : 'SYNC'}
            </span>
            {onOpenCommand && !isStandalone && (
              <button
                type="button"
                onClick={onOpenCommand}
                className="rounded-lg border border-[#7A4B36] bg-[#4A2C20] px-2.5 py-1 text-[10px] font-semibold text-[#FAF3E8] hover:bg-[#5C3422]"
              >
                Control Room
              </button>
            )}
          </div>
        </div>

        {/* Install PWA prompt on supported mobile browsers */}
        {!isStandalone && installPrompt && (
          <button
            type="button"
            onClick={async () => {
              await installPrompt.prompt();
              setInstallPrompt(null);
            }}
            className="flex w-full items-center justify-center gap-2 rounded-xl border border-[#8B4D2B] bg-[#FAF3E8] px-4 py-2.5 text-xs font-bold text-[#362017] shadow-sm hover:bg-[#EFE3D3]"
          >
            <Download className="h-4 w-4 text-[#5C3422]" />
            Install Rakshak-108 SOS App to Phone Home Screen
          </button>
        )}

        {/* Automatic Location Bar (Zero Typing) */}
        <div className="flex items-center justify-between rounded-xl border border-[#CBB59D] bg-[#FFFDF9] px-3.5 py-2.5 text-xs shadow-sm">
          <div className="flex items-center gap-2 text-[#4E2E20]">
            <MapPin className="h-4 w-4 shrink-0 text-[#7A4B36]" />
            <span>
              {gpsState === 'locked' && gps
                ? `GPS Locked (${gps.lat.toFixed(4)}, ${gps.lon.toFixed(4)})`
                : gpsState === 'acquiring'
                ? 'Checking phone GPS...'
                : 'Voice Landmark Extraction Active (Speak area name)'}
            </span>
          </div>
          <span className="font-mono text-[10px] font-semibold text-[#8D6E63]">{deviceId}</span>
        </div>

        {/* Core Voice Recording & One-Click Send Card */}
        <div className="rounded-2xl border-2 border-[#CBB59D] bg-[#FFFDF9] p-6 text-center shadow-sm">
          <h2 className="text-base font-bold text-[#2B1810]">
            Speak Your Emergency
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-[#5D4037]">
            Speak naturally in English or Telugu. Mention what happened and the place — our backend extracts everything automatically once you press Send.
          </p>

          <div className="mt-6 flex flex-col items-center">
            {!recording && !recordedFile && (
              <button
                type="button"
                disabled={sending}
                onClick={startRecording}
                className="flex h-32 w-32 flex-col items-center justify-center rounded-full border-4 border-[#CBB59D] bg-[#362017] text-[#FFFDF9] shadow-lg transition hover:scale-[1.02] hover:bg-[#2B1810] disabled:opacity-50"
              >
                <Mic className="h-9 w-9" />
                <span className="mt-1.5 text-xs font-bold uppercase tracking-wider">Record</span>
              </button>
            )}

            {recording && (
              <button
                type="button"
                onClick={stopRecording}
                className="flex h-32 w-32 animate-pulse flex-col items-center justify-center rounded-full border-4 border-[#8B4D2B] bg-[#2B1810] text-[#FFFDF9] shadow-lg"
              >
                <Square className="h-8 w-8" />
                <span className="mt-1.5 font-mono text-sm font-bold">{fmtTime(recSeconds)}</span>
                <span className="text-[10px] uppercase tracking-wider text-[#E6C9A8]">Tap Stop</span>
              </button>
            )}

            {recordedFile && !recording && (
              <div className="w-full space-y-3">
                <div className="rounded-xl border border-[#E5D5C0] bg-[#FAF3E8] p-3">
                  <div className="text-xs font-semibold text-[#362017]">
                    Voice Message Ready ({fmtTime(recSeconds)})
                  </div>
                  {previewUrl && (
                    <audio controls src={previewUrl} className="mt-2 h-9 w-full" />
                  )}
                </div>

                <div className="flex gap-2.5">
                  <button
                    type="button"
                    disabled={sending}
                    onClick={startRecording}
                    className="flex items-center justify-center gap-1.5 rounded-xl border border-[#CBB59D] bg-[#FFFDF9] px-4 py-3 text-xs font-semibold text-[#5C3422] hover:bg-[#FAF3E8]"
                  >
                    <RotateCcw className="h-4 w-4" /> Re-record
                  </button>
                  <button
                    type="button"
                    disabled={sending}
                    onClick={() => sendVoiceFile(recordedFile)}
                    className="flex flex-1 items-center justify-center gap-2 rounded-xl bg-[#362017] px-5 py-3 text-sm font-bold text-[#FFFDF9] shadow-md hover:bg-[#2B1810] disabled:opacity-50"
                  >
                    <Send className="h-4 w-4" />
                    {sending ? 'Sending & Processing...' : 'Send Emergency Alert'}
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Native Phone Recorder / Audio File Fallback (works cleanly even without HTTPS mic!) */}
          <div className="mt-5 border-t border-[#E5D5C0] pt-4">
            <label className="inline-flex cursor-pointer items-center gap-2 rounded-xl border border-[#CBB59D] bg-[#FAF3E8] px-4 py-2 text-xs font-semibold text-[#4E2E20] hover:bg-[#EFE3D3]">
              <Upload className="h-3.5 w-3.5 text-[#7A4B36]" />
              Or Record via Phone Mic / Pick Voice File
              <input
                type="file"
                accept="audio/*"
                capture="user"
                disabled={sending}
                onChange={handleNativeAudioPick}
                className="hidden"
              />
            </label>
          </div>
        </div>

        {err && (
          <div className="rounded-xl border border-[#5C3422] bg-[#EFE3D3] p-3.5 text-xs font-medium text-[#2B1810]">
            {err}
          </div>
        )}

        {/* Live Processing & Dispatch Status Receipt */}
        {(trackedIncident || tracking) && (
          <div className="rounded-2xl border-2 border-[#8B4D2B] bg-[#FFFDF9] p-4 shadow-sm">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-[#5C3422]">
                <CheckCircle2 className="h-4 w-4 text-[#362017]" />
                Alert Received by Rakshak-108 Command
              </span>
              {elapsedMs !== null && (
                <span className="flex items-center gap-1 text-[11px] font-semibold text-[#7A4B36]">
                  <Clock className="h-3 w-3" /> {(elapsedMs / 1000).toFixed(1)}s
                </span>
              )}
            </div>

            {receiptTranscript && (
              <div className="mt-2.5 rounded-xl border border-[#E5D5C0] bg-[#FAF3E8] p-3 text-xs text-[#4E2E20]">
                <div className="text-[10px] font-bold uppercase tracking-wider text-[#795548]">
                  Transcribed Voice Message
                </div>
                <p className="mt-1 font-medium text-[#2B1810]">"{receiptTranscript}"</p>
              </div>
            )}

            <div className="mt-3 text-xs text-[#4E2E20]">
              <div className="font-bold text-[#2B1810]">{displayTitle}</div>
              <div className="mt-0.5 text-[#5D4037]">Zone: {displayZone}</div>
              {displayVuln && (
                <div className="mt-1 text-[11px] font-medium text-[#6D3B1E]">
                  Auto-flagged sensitive zone: {displayVuln}
                </div>
              )}
            </div>

            {/* Live Dispatch Outcome synced from Control Room */}
            <div className="mt-3 rounded-xl border border-[#CBB59D] bg-[#F5EDE2] p-3 text-xs">
              {activeDispatches.length > 0 ? (
                <div>
                  <div className="font-bold text-[#2B1810]">
                    Help Dispatched — Units En Route!
                  </div>
                  <div className="mt-1 text-[#4E2E20]">
                    {activeDispatches.map((m) => `${m.unit_callsign} (~${Math.round(m.eta_min)} min)`).join(', ')}
                  </div>
                </div>
              ) : pendingAllocations.length > 0 ? (
                <div>
                  <div className="font-bold text-[#4E2E20]">
                    Units Selected — Awaiting Commander Approval
                  </div>
                  <div className="mt-0.5 text-[#5D4037]">
                    Recommended:{' '}
                    {pendingAllocations.map((a) => `${a.unit_callsign} (~${Math.round(a.eta_min)} min)`).join(', ')}
                  </div>
                </div>
              ) : (
                <div className="font-semibold text-[#4E2E20]">
                  Processing dispatch status ({displayStatus})...
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
