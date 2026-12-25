import React from 'react';
import {
  Activity,
  AlertTriangle,
  Battery,
  CheckCircle2,
  Cpu,
  HardDrive,
  Maximize2,
  Mic,
  MicOff,
  Minimize2,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Square,
  Terminal,
  Wifi,
  WifiOff,
  XCircle,
} from 'lucide-react';
import type {
  AgentState,
  AuditEntry,
  IntegrityReport,
  SystemStats,
  ToolStep,
  VoiceStatus,
} from '../types';

interface JarvisStatusHomeProps {
  connected: boolean;
  state: AgentState;
  voice: VoiceStatus;
  activeTool: string | null;
  liveSteps: ToolStep[];
  audit: AuditEntry[];
  stats: SystemStats | null;
  integrity: IntegrityReport | null;
  compact: boolean;
  onToggleCompact: () => void;
  onToggleMute: () => void;
  onOpenTerminal: () => void;
  onOpenSettings: () => void;
  onCancel: () => void;
}

const STATE_META: Record<string, { label: string; color: string; pulse: boolean }> = {
  idle: { label: 'STANDBY', color: 'text-emerald-400', pulse: false },
  listening: { label: 'LISTENING', color: 'text-rose-400', pulse: true },
  wake_listening: { label: 'STANDBY · MIC LIVE', color: 'text-emerald-400', pulse: false },
  transcribing: { label: 'TRANSCRIBING', color: 'text-amber-300', pulse: true },
  thinking: { label: 'ANALYZING', color: 'text-sky-300', pulse: true },
  executing: { label: 'EXECUTING', color: 'text-rose-400', pulse: true },
  awaiting_approval: { label: 'AWAITING APPROVAL', color: 'text-amber-400', pulse: true },
  speaking: { label: 'SPEAKING', color: 'text-cyan-300', pulse: true },
  mic_overloaded: { label: 'MIC OVERLOADED', color: 'text-amber-400', pulse: true },
  error: { label: 'ATTENTION', color: 'text-red-400', pulse: false },
};

function formatToolLabel(name: string | null | undefined): string {
  if (!name) return '';
  return name.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatAge(tsSeconds: number): string {
  const sec = Math.max(0, Math.round(Date.now() / 1000 - tsSeconds));
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m`;
  return `${Math.floor(sec / 3600)}h`;
}

export const JarvisStatusHome: React.FC<JarvisStatusHomeProps> = ({
  connected,
  state,
  voice,
  activeTool,
  liveSteps,
  audit,
  stats,
  integrity,
  compact,
  onToggleCompact,
  onToggleMute,
  onOpenTerminal,
  onOpenSettings,
  onCancel,
}) => {
  const isBusy = state === 'thinking' || state === 'executing' || state === 'awaiting_approval' || state === 'speaking';
  const effectiveKey = voice.state === 'mic_overloaded' ? 'mic_overloaded' : state === 'idle' && voice.state === 'wake_listening' ? 'wake_listening' : voice.state === 'transcribing' ? 'transcribing' : state;
  const meta = STATE_META[effectiveKey] || STATE_META.idle;
  const integrityOk = integrity !== null && integrity.verified === true;
  const integrityFailed = integrity !== null && integrity.verified === false;

  const recentTasks = audit
    .filter((a) => a.tool_name && a.event_type === 'tool_call')
    .slice(0, compact ? 4 : 6);

  const activeTaskText = (() => {
    if (voice.state === 'mic_overloaded') return 'Lower mic gain or wait for auto-adjust';
    if (activeTool) return `${formatToolLabel(activeTool)} in progress`;
    if (state === 'thinking') return 'Planning next OS action…';
    if (state === 'awaiting_approval') return 'Confirmation required to proceed';
    if (state === 'speaking') return 'Delivering spoken response';
    if (voice.state === 'transcribing') return 'Decoding voice command…';
    if (voice.muted) return 'Microphone paused by privacy switch';
    if (!voice.audio_available) return 'No active microphone detected';
    return 'All systems nominal · Say "Hey Vision"';
  })();

  const cpuPct = Math.round(stats?.cpu_percent ?? 0);
  const ramPct = Math.round(stats?.ram_percent ?? 0);
  const diskPct = Math.round(stats?.disk_percent ?? 0);
  const batPct = stats?.battery ? Math.round(stats.battery.percent) : null;

  return (
    <div
      className={`h-screen w-screen flex flex-col justify-between text-slate-100 select-none overflow-hidden ${
        compact ? 'p-3' : 'p-6'
      }`}
      style={{
        background: compact
          ? 'linear-gradient(155deg, rgba(8,10,16,0.92), rgba(14,8,14,0.88))'
          : 'radial-gradient(circle at 50% 42%, rgba(255,31,61,0.16), rgba(5,6,10,0.95) 58%)',
      }}
    >
      {/* Top Holographic Bar */}
      <div className="flex items-center justify-between gap-2 pb-2 border-b border-white/10">
        <div className="flex items-center gap-2 min-w-0">
          <span
            className={`w-2 h-2 rounded-full shrink-0 ${meta.pulse ? 'animate-pulse' : ''}`}
            style={{ background: integrityFailed ? '#ef4444' : 'var(--vision-accent)', boxShadow: 'var(--vision-glow)' }}
          />
          <span className="font-mono text-[11px] tracking-[0.26em] font-semibold truncate">VISION</span>
          <span className={`font-mono text-[10px] tracking-wider ${meta.color} truncate`}>{meta.label}</span>
        </div>

        <div className="flex items-center gap-1.5 font-mono text-[10px] shrink-0">
          <span className={`flex items-center gap-1 ${connected ? 'text-emerald-400' : 'text-red-400'}`} title="Core link">
            {connected ? <Wifi className="w-3 h-3" /> : <WifiOff className="w-3 h-3" />}
          </span>
          <span
            className={`flex items-center gap-0.5 px-1.5 py-0.5 rounded border ${
              integrityOk
                ? 'border-emerald-500/40 text-emerald-300'
                : integrityFailed
                  ? 'border-red-500/50 text-red-300'
                  : 'border-amber-500/40 text-amber-300'
            }`}
            title="Pack integrity"
          >
            {integrityOk ? <ShieldCheck className="w-2.5 h-2.5" /> : <ShieldAlert className="w-2.5 h-2.5" />}
            {integrityOk ? 'SEALED' : integrityFailed ? 'LOCKED' : 'CHECK'}
          </span>
          <button
            onClick={onToggleMute}
            className={`p-1 rounded border transition ${
              voice.muted ? 'border-amber-500/40 text-amber-300 bg-amber-500/10' : 'border-white/10 text-slate-300 hover:bg-white/10'
            }`}
            title={voice.muted ? 'Unmute microphone' : 'Mute microphone'}
          >
            {voice.muted ? <MicOff className="w-3 h-3" /> : <Mic className="w-3 h-3" />}
          </button>
          <button onClick={onOpenTerminal} className="p-1 rounded border border-white/10 text-slate-300 hover:bg-white/10" title="Terminal">
            <Terminal className="w-3 h-3" />
          </button>
          <button onClick={onToggleCompact} className="p-1 rounded border border-white/10 text-slate-300 hover:bg-white/10" title={compact ? 'Expand HUD' : 'Compact widget'}>
            {compact ? <Maximize2 className="w-3 h-3" /> : <Minimize2 className="w-3 h-3" />}
          </button>
          <button onClick={onOpenSettings} className="p-1 rounded border border-white/10 text-slate-300 hover:bg-white/10" title="Settings">
            <Settings className="w-3 h-3" />
          </button>
        </div>
      </div>

      {/* Main Jarvis Reactor + Live Task Status */}
      <div className={`flex-1 min-h-0 flex ${compact ? 'flex-col gap-2.5 py-2' : 'items-center justify-center gap-8 py-6'}`}>
        {/* Reactor Core + Current Task */}
        <div className={`flex items-center ${compact ? 'gap-3' : 'flex-col gap-4'}`}>
          <div className={`relative shrink-0 ${compact ? 'w-14 h-14' : 'w-44 h-44'}`}>
            <svg viewBox="0 0 120 120" className="w-full h-full">
              <circle cx="60" cy="60" r="54" fill="none" stroke="rgba(255,31,61,0.18)" strokeWidth="1.5" />
              <circle
                cx="60"
                cy="60"
                r="48"
                fill="none"
                stroke="var(--vision-accent)"
                strokeWidth="2"
                strokeDasharray="18 10 6 10"
                className={meta.pulse ? 'orb-spin-fast' : 'orb-spin'}
              />
              <circle
                cx="60"
                cy="60"
                r="38"
                fill="none"
                stroke="rgba(226,232,240,0.32)"
                strokeWidth="1"
                strokeDasharray="8 6"
                className="orb-spin-rev"
              />
              <circle cx="60" cy="60" r="22" fill="rgba(255,31,61,0.16)" stroke="var(--vision-accent)" strokeWidth="1.5" />
              <circle cx="60" cy="60" r="9" fill="var(--vision-accent)" className={meta.pulse ? 'animate-pulse' : ''} />
            </svg>
          </div>

          <div className={`min-w-0 ${compact ? 'flex-1' : 'text-center max-w-xs'}`}>
            <div className="font-mono text-[10px] tracking-[0.22em] text-slate-400">ACTIVE TASK</div>
            <div className={`font-medium text-slate-100 truncate ${compact ? 'text-xs mt-0.5' : 'text-sm mt-1'}`}>
              {activeTaskText}
            </div>
            {isBusy && (
              <button
                onClick={onCancel}
                className="mt-1.5 inline-flex items-center gap-1 px-2 py-0.5 rounded border border-red-500/40 bg-red-500/15 text-red-200 font-mono text-[10px] hover:bg-red-500/25 transition"
              >
                <Square className="w-2.5 h-2.5" />
                STOP
              </button>
            )}
          </div>
        </div>

        {/* Task Feed (Live steps + recent completed actions) */}
        <div className={`${compact ? 'flex-1 min-h-0' : 'w-80 max-h-72'} rounded-lg border border-white/10 bg-black/35 p-2.5 flex flex-col gap-1.5 overflow-hidden`}>
          <div className="flex items-center justify-between font-mono text-[9px] tracking-[0.2em] text-slate-400 border-b border-white/5 pb-1">
            <span className="flex items-center gap-1">
              <Activity className="w-2.5 h-2.5 text-rose-400" />
              TASK STATUS
            </span>
            <span>{liveSteps.length > 0 ? `${liveSteps.length} ACTIVE` : `${recentTasks.length} RECENT`}</span>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto space-y-1 font-mono text-[11px]">
            {liveSteps.slice(-4).map((s) => (
              <div key={`live-${s.step}-${s.tool}`} className="flex items-center justify-between gap-2 px-1.5 py-0.5 rounded bg-white/5">
                <span className="flex items-center gap-1.5 truncate">
                  {s.status === 'ok' ? (
                    <CheckCircle2 className="w-3 h-3 text-emerald-400 shrink-0" />
                  ) : s.status === 'blocked' || s.status === 'error' || s.status === 'invalid' ? (
                    <XCircle className="w-3 h-3 text-red-400 shrink-0" />
                  ) : (
                    <AlertTriangle className="w-3 h-3 text-amber-400 shrink-0" />
                  )}
                  <span className="truncate">{formatToolLabel(s.tool)}</span>
                </span>
                <span className="text-[9px] text-slate-400 uppercase shrink-0">{s.status}</span>
              </div>
            ))}

            {liveSteps.length === 0 && recentTasks.length === 0 && (
              <div className="text-[10px] text-slate-500 py-2 text-center">No tasks executed yet</div>
            )}

            {liveSteps.length === 0 &&
              recentTasks.map((entry) => (
                <div key={entry.id} className="flex items-center justify-between gap-2 px-1.5 py-0.5 rounded hover:bg-white/5">
                  <span className="flex items-center gap-1.5 truncate">
                    {entry.decision === 'executed' || entry.decision === 'executed_discovered' ? (
                      <CheckCircle2 className="w-3 h-3 text-emerald-400 shrink-0" />
                    ) : entry.decision === 'blocked' || entry.decision === 'taint_blocked' || entry.decision === 'loop_prevented' ? (
                      <XCircle className="w-3 h-3 text-red-400 shrink-0" />
                    ) : (
                      <AlertTriangle className="w-3 h-3 text-amber-400 shrink-0" />
                    )}
                    <span className="truncate text-slate-200">{formatToolLabel(entry.tool_name)}</span>
                  </span>
                  <span className="text-[9px] text-slate-500 shrink-0">{formatAge(entry.ts)}</span>
                </div>
              ))}
          </div>
        </div>
      </div>

      {/* Bottom Compact Telemetry Strip */}
      <div className="pt-1.5 border-t border-white/10 grid grid-cols-4 gap-2 font-mono text-[10px] text-slate-300">
        <div className="flex items-center gap-1" title="CPU">
          <Cpu className="w-3 h-3 text-rose-400 shrink-0" />
          <span>{cpuPct}%</span>
        </div>
        <div className="flex items-center gap-1" title="Memory">
          <Activity className="w-3 h-3 text-sky-400 shrink-0" />
          <span>{ramPct}%</span>
        </div>
        <div className="flex items-center gap-1" title="Disk">
          <HardDrive className="w-3 h-3 text-slate-400 shrink-0" />
          <span>{diskPct}%</span>
        </div>
        <div className="flex items-center justify-end gap-1" title="Battery">
          <Battery className="w-3 h-3 text-emerald-400 shrink-0" />
          <span>{batPct !== null ? `${batPct}%` : 'AC'}</span>
        </div>
      </div>
    </div>
  );
};
