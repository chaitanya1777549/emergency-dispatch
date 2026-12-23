import React, { useState } from 'react';
import { ArrowRight, Eye, EyeOff, Lock, Mail, Settings, Shield, Smartphone } from 'lucide-react';
import { api, getApiOrigin, setApiOrigin, setAuthSession } from '../api/client';
import { CommanderUser } from '../types';

interface Props {
  onAuthenticated: (token: string, user: CommanderUser) => void;
  onSwitchToSos: () => void;
}

export const CommanderLogin: React.FC<Props> = ({ onAuthenticated, onSwitchToSos }) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showServerCfg, setShowServerCfg] = useState(false);
  const [backendInput, setBackendInput] = useState<string>(() => getApiOrigin());

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!email.trim() || !password) {
      setError('Enter commander email and password.');
      return;
    }
    setLoading(true);
    try {
      const auth = await api.login(email.trim(), password);
      setAuthSession(auth.access_token, auth.user);
      onAuthenticated(auth.access_token, auth.user);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Authentication failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-[#F3EAE0] px-4 py-8 text-[#2B1810]">
      <div className="w-full max-w-md overflow-hidden rounded-3xl border-2 border-[#CBB59D] bg-[#FFFDF9] shadow-xl">
        {/* Espresso Brown Executive Top Header */}
        <div className="border-b-2 border-[#5C3422] bg-[#2B1810] px-6 py-5 text-[#FAF4EC]">
          <div className="flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-[#7A4B36] bg-[#4A2C20] text-[#EBD7BE]">
              <Shield className="h-6 w-6" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-lg font-bold tracking-tight text-[#FFFDF9]">Rakshak-108</h1>
                <span className="rounded-full border border-[#7A4B36] bg-[#4A2C20] px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-[#EBD7BE]">
                  Command Gate
                </span>
              </div>
              <p className="text-xs text-[#D5BEA4]">
                AP-108/101 Emergency Dispatch • Visakhapatnam &amp; Vizianagaram
              </p>
            </div>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-6">
          <div>
            <h2 className="text-base font-bold text-[#2B1810]">Commander Sign In</h2>
            <p className="mt-0.5 text-xs text-[#6D4C41]">
              Human-in-the-loop dispatch authority requires verified commander credentials.
            </p>
          </div>

          {error && (
            <div className="rounded-xl border border-[#8B4D2B] bg-[#FAF3E8] px-3.5 py-2.5 text-xs font-semibold text-[#5C3422]">
              {error}
            </div>
          )}

          <div>
            <label className="block text-xs font-bold text-[#362017]">Commander Email</label>
            <div className="relative mt-1.5">
              <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#8D6E63]" />
              <input
                type="email"
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="commander@gmail.com"
                className="w-full rounded-xl border border-[#CBB59D] bg-[#FAF4EC] py-2.5 pl-10 pr-3 text-sm text-[#2B1810] outline-none focus:border-[#8B4D2B]"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-bold text-[#362017]">Password</label>
            <div className="relative mt-1.5">
              <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#8D6E63]" />
              <input
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter commander password"
                className="w-full rounded-xl border border-[#CBB59D] bg-[#FAF4EC] py-2.5 pl-10 pr-10 text-sm text-[#2B1810] outline-none focus:border-[#8B4D2B]"
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                className="absolute right-3 top-1/2 -translate-y-1/2 text-[#6D4C41] hover:text-[#2B1810]"
                aria-label={showPassword ? 'Hide password' : 'Show password'}
              >
                {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={loading}
            className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#2B1810] px-4 py-3 text-sm font-bold text-[#FFFDF9] shadow-md transition hover:bg-[#362017] disabled:opacity-60"
          >
            {loading ? 'Verifying Credentials...' : 'Enter Rakshak-108 Command Center'}
            {!loading && <ArrowRight className="h-4 w-4" />}
          </button>

          {/* Direct Citizen SOS Bypass (No login required for reporting emergencies) */}
          <div className="border-t border-[#E5D5C0] pt-4">
            <button
              type="button"
              onClick={onSwitchToSos}
              className="flex w-full items-center justify-center gap-2 rounded-xl border border-[#CBB59D] bg-[#FAF4EC] px-4 py-2.5 text-xs font-bold text-[#5C3422] transition hover:bg-[#EFE3D3]"
            >
              <Smartphone className="h-4 w-4 text-[#8B4D2B]" />
              Citizen Emergency? Open Rakshak-108 Voice SOS (/sos)
            </button>
          </div>

          {/* Optional Backend Server URL Toggle */}
          <div className="text-center">
            <button
              type="button"
              onClick={() => setShowServerCfg((v) => !v)}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-[#8D6E63] hover:text-[#5C3422]"
            >
              <Settings className="h-3 w-3" /> Server URL Settings
            </button>
            {showServerCfg && (
              <div className="mt-2 rounded-xl border border-[#E5D5C0] bg-[#FAF4EC] p-3 text-left">
                <label className="text-[10px] font-bold uppercase text-[#6D4C41]">
                  FastAPI Backend Origin
                </label>
                <div className="mt-1 flex gap-2">
                  <input
                    type="text"
                    value={backendInput}
                    onChange={(e) => setBackendInput(e.target.value)}
                    placeholder="https://ap108-emergency-backend.onrender.com"
                    className="flex-1 rounded-lg border border-[#CBB59D] bg-[#FFFDF9] px-2.5 py-1 text-xs text-[#2B1810]"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      setApiOrigin(backendInput);
                      window.location.reload();
                    }}
                    className="rounded-lg bg-[#5C3422] px-3 py-1 text-xs font-semibold text-white"
                  >
                    Save
                  </button>
                </div>
              </div>
            )}
          </div>
        </form>
      </div>
    </div>
  );
};
