import React from 'react';
import { Cpu, HardDrive, Lock, MemoryStick, ShieldAlert, Terminal, FolderOpen, Globe } from 'lucide-react';
import type { IntegrityReport, SystemStats, VoiceStatus } from '../types';

interface Props {
  stats: SystemStats | null;
  modelId: string;
  llmOnline: boolean;
  tokensPerSec: number;
  integrity: IntegrityReport | null;
  voice: VoiceStatus;
  onQuickAction: (prompt: string) => void;
  onToggleTerminal: () => void;
}

const Meter: React.FC<{ label: string; value: number; detail: string; icon: React.ReactNode }> = ({
  label,
  value,
  detail,
  icon,
}) => (
  <div className="space-y-1">
    <div className="flex items-center justify-between text-[11px] font-mono">
      <span className="flex items-center gap-1.5 text-slate-300">
        {icon} {label}
      </span>
      <span className="text-slate-400">{detail}</span>
    </div>
    <div className="h-1.5 rounded-full bg-white/10 overflow-hidden">
      <div
        className="h-full rounded-full transition-all duration-500"
        style={{ width: `${Math.min(100, Math.max(2, value))}%`, background: 'var(--vision-accent)' }}
      />
    </div>
  </div>
);

export const TelemetryRail: React.FC<Props> = ({
  stats,
  modelId,
  llmOnline,
  tokensPerSec,
  integrity,
  voice,
  onQuickAction,
  onToggleTerminal,
}) => {
  const verified = integrity?.verified === true;
  const checking = integrity === null;

  return (
    <aside className="w-64 shrink-0 flex flex-col gap-3">
      {/* Sealed Model Pack Status (NO swap controls by design) */}
      <div className="hud-panel rounded-2xl p-3.5 space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-[10px] font-mono tracking-[0.2em] text-slate-400 uppercase">Sealed LLM Pack</span>
          <span
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-mono ${
              checking
                ? 'bg-amber-500/15 text-amber-300 border border-amber-500/40'
                : verified
                ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/40'
                : 'bg-red-500/15 text-red-300 border border-red-500/40'
            }`}
          >
            {verified ? <Lock className="w-3 h-3" /> : <ShieldAlert className="w-3 h-3" />}
            {checking ? 'CHECKING...' : verified ? 'LOCKED · VERIFIED' : 'INTEGRITY ALERT'}
          </span>
        </div>
        <div className="text-xs font-mono text-white truncate" title={modelId}>
          {modelId}
        </div>
        <div className="flex items-center justify-between text-[10px] font-mono text-slate-400">
          <span>sha256: {integrity?.model_sha256_short || '...'}</span>
          <span className={llmOnline ? 'text-emerald-400' : 'text-amber-400'}>{llmOnline ? 'ONLINE' : 'STANDBY'}</span>
        </div>
        <div className="text-[10px] font-mono text-slate-500">
          {tokensPerSec > 0 ? `${tokensPerSec.toFixed(1)} tok/s · ` : ''}read-only SquashFS · CPU-only
        </div>
      </div>

      {/* Live System Telemetry */}
      <div className="hud-panel rounded-2xl p-3.5 space-y-3">
        <div className="text-[10px] font-mono tracking-[0.2em] text-slate-400 uppercase">System Telemetry</div>
        <Meter
          label="CPU"
          value={stats?.cpu_percent ?? 0}
          detail={`${stats?.cpu_percent ?? 0}% (${stats?.cpu_cores_logical ?? '-'}T)`}
          icon={<Cpu className="w-3.5 h-3.5" />}
        />
        <Meter
          label="RAM"
          value={stats?.ram_percent ?? 0}
          detail={`${stats?.ram_used_gb ?? 0}/${stats?.ram_total_gb ?? 0}G`}
          icon={<MemoryStick className="w-3.5 h-3.5" />}
        />
        <Meter
          label="DISK"
          value={stats?.disk_percent ?? 0}
          detail={`${stats?.disk_percent ?? 0}%`}
          icon={<HardDrive className="w-3.5 h-3.5" />}
        />
        <div className="pt-1 border-t border-white/10 text-[10px] font-mono text-slate-400 flex justify-between">
          <span>Voice: {voice.audio_available ? (voice.muted ? 'MUTED' : voice.state.toUpperCase()) : 'HEADLESS'}</span>
          <span>Up {Math.round(stats?.uptime_minutes ?? 0)}m</span>
        </div>
      </div>

      {/* Quick Dock */}
      <div className="hud-panel rounded-2xl p-3.5 space-y-2">
        <div className="text-[10px] font-mono tracking-[0.2em] text-slate-400 uppercase">Quick Launch</div>
        <div className="grid grid-cols-1 gap-1.5">
          <button
            onClick={onToggleTerminal}
            className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-xs font-mono transition"
          >
            <Terminal className="w-3.5 h-3.5" /> Embedded Terminal
          </button>
          <button
            onClick={() => onQuickAction('Open the file manager.')}
            className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-xs font-mono transition"
          >
            <FolderOpen className="w-3.5 h-3.5" /> Files
          </button>
          <button
            onClick={() => onQuickAction('Open the browser.')}
            className="flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-xs font-mono transition"
          >
            <Globe className="w-3.5 h-3.5" /> Browser
          </button>
        </div>
      </div>
    </aside>
  );
};
