import React, { useEffect, useRef, useState } from 'react';
import QRCode from 'qrcode';
import {
  CheckCircle2,
  Clock,
  ExternalLink,
  FileAudio,
  Mic,
  PhoneCall,
  QrCode,
  Radio,
  Smartphone,
  Square,
  Upload,
  Wrench,
} from 'lucide-react';
import { api } from '../api/client';
import { AppStateResponse, ResourceUnit, UnitStatus } from '../types';

interface Props {
  resources: ResourceUnit[];
  onStateSynced: (next: AppStateResponse) => void;
  onSwitchToCommand: () => void;
  onSwitchToSos: () => void;
}

export const IntakePortal: React.FC<Props> = ({
  resources,
  onStateSynced,
  onSwitchToCommand,
  onSwitchToSos,
}) => {
  const [sosBaseUrl, setSosBaseUrl] = useState<string>(() => window.location.origin);
  const [qrDataUrl, setQrDataUrl] = useState<string>('');
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState(false);
  const [slaMsg, setSlaMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [feedLog, setFeedLog] = useState<string[]>([]);

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);

  useEffect(() => {
    api
      .getNetworkInfo()
      .then((info) => {
        if (
          (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') &&
          info.lan_ip &&
          info.lan_ip !== '127.0.0.1'
        ) {
          const port = window.location.port ? `:${window.location.port}` : '';
          setSosBaseUrl(`http://${info.lan_ip}${port}`);
        }
      })
      .catch(() => {
        // Keep window.location.origin fallback
      });
  }, []);

  const fullSosUrl = `${sosBaseUrl.replace(/\/+$/, '')}/sos`;

  useEffect(() => {
    QRCode.toDataURL(fullSosUrl, {
      width: 220,
      margin: 2,
      color: { dark: '#2B1810', light: '#FFFDF9' },
    })
      .then(setQrDataUrl)
      .catch(() => setQrDataUrl(''));
  }, [fullSosUrl]);

  const appendLog = (entry: string) => {
    const stamp = new Date().toLocaleTimeString([], { hour12: false });
    setFeedLog((prev) => [`${stamp} • ${entry}`, ...prev.slice(0, 7)]);
  };

  const transmitAudioBatch = async (
    audioList: File[],
    channel: 'AUDIO_WHISPER' | 'LIVE_MIC' | 'MOBILE_SOS'
  ) => {
    if (!audioList.length) return;
    setBusy(true);
    setErr(null);
    const t0 = performance.now();
    try {
      const next = await api.uploadAudioBatch(audioList, { sourceChannel: channel });
      const elapsedSec = ((performance.now() - t0) / 1000).toFixed(2);
      onStateSynced(next);
      const receipt = next.intake_receipt;
      const summary = receipt?.incident_title
        ? `${receipt.incident_title} (${elapsedSec}s)`
        : `${audioList.length} recording(s) processed (${elapsedSec}s)`;
      setSlaMsg(`Voice processed automatically in ${elapsedSec}s → ${summary}`);
      appendLog(summary);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Audio processing failed');
    } finally {
      setBusy(false);
    }
  };

  // Zero-click auto-ingest as soon as audio files are dropped/selected
  const handleAudioDropOrPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files.length > 0) {
      const dropped = Array.from(e.target.files);
      e.target.value = '';
      transmitAudioBatch(dropped, 'AUDIO_WHISPER');
    }
  };

  const toggleMic = async () => {
    if (recording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setRecording(false);
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      chunksRef.current = [];
      mr.ondataavailable = (ev) => {
        if (ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      mr.onstop = () => {
        const blob = new Blob(chunksRef.current, { type: 'audio/webm' });
        const micFile = new File([blob], `live_108_call_${Date.now()}.webm`, { type: 'audio/webm' });
        stream.getTracks().forEach((t) => t.stop());
        transmitAudioBatch([micFile], 'LIVE_MIC');
      };
      mr.start();
      mediaRecorderRef.current = mr;
      setRecording(true);
    } catch {
      setErr('Microphone permission denied or unavailable.');
    }
  };

  const handleSendFiveCallBurst = async () => {
    setBusy(true);
    setErr(null);
    const t0 = performance.now();
    try {
      const now = new Date().toISOString();
      const next = await api.fuseReports([
        {
          report_id: `BURST-${Date.now()}-1`,
          caller_text: 'Major bus and lorry pileup on NH-16 near Tagarapuvalasa Bridge, multiple injured!',
          location_phrase: 'Tagarapuvalasa',
          timestamp_iso: now,
          people_affected: 8,
          vulnerable_site: true,
          escalation_risk: 0.80,
          source_channel: 'MOBILE_SOS',
        },
        {
          report_id: `BURST-${Date.now()}-2`,
          caller_text: 'Highway collision right by Tagarapuvalasa Gosthani bridge, traffic stopped',
          location_phrase: 'Tagarapuvalasa Bridge',
          timestamp_iso: now,
          people_affected: 7,
          vulnerable_site: true,
          escalation_risk: 0.78,
          source_channel: 'MOBILE_SOS',
        },
        {
          report_id: `BURST-${Date.now()}-3`,
          caller_text: 'Overturned truck and RTC bus accident near Chittivalasa Tagarapuvalasa NH16',
          location_phrase: 'Chittivalasa',
          timestamp_iso: now,
          people_affected: 9,
          vulnerable_site: true,
          escalation_risk: 0.82,
          source_channel: 'MOBILE_SOS',
        },
        {
          report_id: `BURST-${Date.now()}-4`,
          caller_text: 'Vehicle accident at Tagarapuvalasa junction, send 108 ambulance and fire truck fast',
          location_phrase: 'Tagarapuvalasa',
          timestamp_iso: now,
          people_affected: 8,
          vulnerable_site: true,
          escalation_risk: 0.78,
          source_channel: 'MOBILE_SOS',
        },
        {
          report_id: `BURST-${Date.now()}-5`,
          caller_text: 'Student collapsed with cardiac arrest inside Raghu Engineering College Dakamarri!',
          location_phrase: 'Raghu Engineering College',
          timestamp_iso: now,
          people_affected: 1,
          vulnerable_site: true,
          escalation_risk: 0.96,
          source_channel: 'MOBILE_SOS',
        },
      ]);
      const elapsedSec = ((performance.now() - t0) / 1000).toFixed(2);
      onStateSynced(next);
      setSlaMsg(`Ingested 5 concurrent mobile voice alerts → Fused & optimized in ${elapsedSec}s!`);
      appendLog(`5-Call Multimodal Burst fused into Control Room (${elapsedSec}s)`);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Burst failed');
    } finally {
      setBusy(false);
    }
  };

  const handleDatasetUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setErr(null);
    try {
      const next = await api.uploadDataset(file);
      onStateSynced(next);
      setSlaMsg(`Loaded dataset '${file.name}' into Control Room.`);
      appendLog(`Dataset '${file.name}' ingested`);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Dataset upload failed');
    } finally {
      setBusy(false);
    }
  };

  const handleToggleUnit = async (u: ResourceUnit) => {
    setBusy(true);
    try {
      const nextStatus: UnitStatus = u.status === 'AVAILABLE' ? 'UNAVAILABLE' : 'AVAILABLE';
      const next = await api.toggleResource(
        u.id,
        nextStatus,
        nextStatus === 'UNAVAILABLE' ? 'Field MDT reported mechanical breakdown' : undefined
      );
      onStateSynced(next);
      setSlaMsg(`${u.callsign} marked ${nextStatus} → Revised plan pushed to Control Room.`);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : 'Unit update failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#5C3422] bg-[#2B1810] p-5 text-[#FAF4EC] shadow-md">
        <div>
          <h2 className="text-base font-bold text-[#FFFDF9]">
            Zero-Form Automated Voice Intake &amp; Mobile SOS Hub
          </h2>
          <p className="mt-0.5 text-xs text-[#EBD7BE]">
            No incident forms required — callers simply record a voice message on any phone and tap Send. AI transcribes, geocodes, detects vulnerable sites via OSM, and updates the Control Room live.
          </p>
        </div>
        <button
          type="button"
          onClick={onSwitchToCommand}
          className="rounded-xl bg-[#A86438] px-4 py-2 text-xs font-bold text-[#FFFDF9] shadow-sm hover:bg-[#8B4D2B]"
        >
          Open Control Room →
        </button>
      </div>

      {slaMsg && (
        <div className="flex items-center gap-2 rounded-xl border border-[#8B4D2B] bg-[#FAF3E8] p-3 text-xs font-medium text-[#2B1810]">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-[#5C3422]" />
          <span>{slaMsg}</span>
        </div>
      )}
      {err && (
        <div className="rounded-xl border border-[#5C3422] bg-[#EFE3D3] p-3 text-xs font-medium text-[#2B1810]">
          {err}
        </div>
      )}

      <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
        {/* Left: Installable Mobile SOS Extension + Live QR Code */}
        <div className="rounded-2xl border border-[#CBB59D] bg-[#FFFDF9] p-5 shadow-sm">
          <div className="flex items-center justify-between gap-2">
            <h3 className="flex items-center gap-2 text-sm font-bold text-[#2B1810]">
              <Smartphone className="h-4 w-4 text-[#7A4B36]" />
              Mobile Voice SOS Extension (Install on Any Phone)
            </h3>
            <button
              type="button"
              onClick={onSwitchToSos}
              className="flex items-center gap-1 rounded-lg bg-[#362017] px-3 py-1 text-[11px] font-bold text-[#FFFDF9] hover:bg-[#2B1810]"
            >
              <ExternalLink className="h-3 w-3" /> Open /sos
            </button>
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-[#5D4037]">
            Scan on Android or iPhone (and tap <b>Add to Home Screen</b>) to install as a standalone one-tap voice SOS app. Callers record speech and tap <b>Send</b> — backend handles everything automatically.
          </p>

          <div className="mt-4 flex flex-col items-center rounded-2xl border border-[#E5D5C0] bg-[#FAF3E8] p-4">
            {qrDataUrl ? (
              <img
                src={qrDataUrl}
                alt="Scan to open AP-108 Mobile Voice SOS"
                className="h-44 w-44 rounded-xl border border-[#CBB59D] bg-[#FFFDF9] p-1"
              />
            ) : (
              <div className="flex h-44 w-44 items-center justify-center rounded-xl border border-[#CBB59D] bg-[#FFFDF9] text-xs text-[#6D4C41]">
                <QrCode className="h-6 w-6" />
              </div>
            )}
            <div className="mt-3 w-full">
              <label className="block text-[10px] font-bold uppercase tracking-wider text-[#6D4C41]">
                Mobile Access URL (auto-LAN or paste HTTPS tunnel URL):
              </label>
              <input
                type="text"
                value={sosBaseUrl}
                onChange={(e) => setSosBaseUrl(e.target.value)}
                className="mt-1 w-full rounded-lg border border-[#CBB59D] bg-[#FFFDF9] px-2.5 py-1.5 font-mono text-[11px] text-[#2B1810]"
              />
              <p className="mt-1.5 text-[11px] text-[#6D4C41]">
                For live phone mic over mobile browser, expose with HTTPS (`cloudflared tunnel --url {window.location.origin}`) or use the phone's native audio recorder button inside `/sos`.
              </p>
            </div>
          </div>
        </div>

        {/* Right: Auto-Drop Voice & Live Desk Voice Stream */}
        <div className="space-y-4">
          <div className="rounded-2xl border border-[#CBB59D] bg-[#FFFDF9] p-5 shadow-sm">
            <h3 className="flex items-center gap-2 text-sm font-bold text-[#2B1810]">
              <FileAudio className="h-4 w-4 text-[#7A4B36]" />
              Auto-Ingest Voice Recordings (Zero Clicks)
            </h3>
            <p className="mt-1 text-xs text-[#5D4037]">
              Drop 1–10 call recordings — Groq Whisper + Gemini/BM25 + CP-SAT execute immediately on drop.
            </p>
            <label className="mt-3 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-[#CBB59D] bg-[#FAF3E8] p-5 text-center hover:border-[#5C3422]">
              <Upload className="h-6 w-6 text-[#7A4B36]" />
              <span className="mt-2 text-xs font-bold text-[#2B1810]">
                {busy ? 'Processing Incoming Voice...' : 'Drop .wav / .mp3 / .webm Calls Here'}
              </span>
              <span className="mt-0.5 text-[11px] text-[#6D4C41]">Starts processing automatically</span>
              <input
                type="file"
                multiple
                accept="audio/*"
                disabled={busy}
                onChange={handleAudioDropOrPick}
                className="hidden"
              />
            </label>
          </div>

          <div className="rounded-2xl border border-[#CBB59D] bg-[#FFFDF9] p-5 shadow-sm">
            <h3 className="flex items-center gap-2 text-sm font-bold text-[#2B1810]">
              <Mic className="h-4 w-4 text-[#5C3422]" />
              Direct Microphone &amp; Multimodal Burst
            </h3>
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={toggleMic}
                className={`flex flex-1 items-center justify-center gap-2 rounded-xl px-3 py-2.5 text-xs font-bold text-[#FFFDF9] ${
                  recording ? 'animate-pulse bg-[#2B1810]' : 'bg-[#7A4B36] hover:bg-[#5C3422]'
                }`}
              >
                {recording ? (
                  <>
                    <Square className="h-3.5 w-3.5" /> Stop &amp; Send Now
                  </>
                ) : (
                  <>
                    <Mic className="h-3.5 w-3.5" /> Record &amp; Send Call
                  </>
                )}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={handleSendFiveCallBurst}
                className="flex items-center gap-1.5 rounded-xl bg-[#362017] px-3.5 py-2.5 text-xs font-bold text-[#FFFDF9] hover:bg-[#2B1810] disabled:opacity-50"
              >
                <PhoneCall className="h-3.5 w-3.5" /> 5-Call Surge
              </button>
              <label className="flex cursor-pointer items-center gap-1.5 rounded-xl border border-[#CBB59D] bg-[#FAF3E8] px-3 py-2.5 text-xs font-semibold text-[#4E2E20] hover:bg-[#EFE3D3]">
                <Upload className="h-3.5 w-3.5" /> CSV/JSON
                <input type="file" accept=".csv,.json" onChange={handleDatasetUpload} className="hidden" />
              </label>
            </div>
          </div>

          {feedLog.length > 0 && (
            <div className="rounded-2xl border border-[#CBB59D] bg-[#FAF3E8] p-4">
              <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-[#5C3422]">
                <Clock className="h-3.5 w-3.5" /> Live Autonomous Processing Log
              </div>
              <div className="space-y-1 text-xs text-[#362017]">
                {feedLog.map((l, idx) => (
                  <div key={idx}>{l}</div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Field Telemetry Simulator */}
      <div className="rounded-2xl border border-[#CBB59D] bg-[#FFFDF9] p-5 shadow-sm">
        <h3 className="mb-3 text-sm font-bold text-[#2B1810]">
          Field Unit Telemetry Simulator (Disable / Restore Vehicles)
        </h3>
        <div className="flex flex-wrap gap-2">
          {resources.map((u) => {
            const avail = u.status === 'AVAILABLE';
            return (
              <button
                key={u.id}
                type="button"
                disabled={busy}
                onClick={() => handleToggleUnit(u)}
                className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium ${
                  avail
                    ? 'border-[#DFD3C3] bg-[#FAF6F0] text-[#3E2723] hover:border-[#6D4C41]'
                    : 'border-[#7A4B36] bg-[#E8D7C3] text-[#2B1810] hover:border-[#4E2E20]'
                }`}
              >
                {avail ? <Wrench className="h-3 w-3 text-[#795548]" /> : <Radio className="h-3 w-3 text-[#5C3422]" />}
                {u.callsign}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
};
