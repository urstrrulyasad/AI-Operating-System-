import React, { useState } from 'react';
import { Accessibility, Gauge, Lock, MessageSquareText, Mic, MicOff, ShieldCheck, SlidersHorizontal, Terminal } from 'lucide-react';
import type { AgentState, ChatEntry, IntegrityReport, VoiceStatus } from '../types';

interface Props {
  state: AgentState;
  voice: VoiceStatus;
  activeTool: string | null;
  messages: ChatEntry[];
  integrity: IntegrityReport | null;
  reducedMotion: boolean;
  a11yMode: boolean;
  onToggleMute: () => void;
  onToggleReducedMotion: () => void;
  onToggleA11y: () => void;
  onOpenConsole: () => void;
  onOpenSettings: () => void;
  onOpenTerminal: () => void;
  onCancel: () => void;
}

const STATUS_TEXT: Record<AgentState, string> = {
  idle: 'STANDBY',
  listening: 'LISTENING',
  thinking: 'ANALYZING',
  executing: 'EXECUTING',
  awaiting_approval: 'APPROVAL REQUIRED',
  speaking: 'RESPONDING',
  error: 'SYSTEM LOCKED',
};

const WAVE_BARS = [14, 24, 38, 52, 34, 60, 44, 28, 48, 30, 20];

export const JarvisOverlay: React.FC<Props> = ({
  state,
  voice,
  activeTool,
  messages,
  integrity,
  reducedMotion,
  a11yMode,
  onToggleMute,
  onToggleReducedMotion,
  onToggleA11y,
  onOpenConsole,
  onOpenSettings,
  onOpenTerminal,
  onCancel,
}) => {
  const [showTranscript, setShowTranscript] = useState(false);

  const effectiveState: AgentState =
    state !== 'idle'
      ? state
      : voice.state === 'listening'
        ? 'listening'
        : voice.state === 'thinking'
          ? 'thinking'
          : voice.state === 'speaking'
            ? 'speaking'
            : 'idle';

  const voiceOnly = state === 'idle' && !voice.muted;
  const isTranscribing = voiceOnly && voice.state === 'transcribing';
  const micOverloaded = voiceOnly && voice.state === 'mic_overloaded';
  const wakeListening = voice.state === 'wake_listening' && !voice.muted;
  const statusText = state === 'idle' && (voice.muted || voice.state === 'muted')
    ? 'MICROPHONE PAUSED'
    : micOverloaded
    ? 'CHECK MICROPHONE'
    : isTranscribing
      ? 'RECOGNIZING SPEECH'
      : wakeListening && state === 'idle'
        ? 'WAITING FOR WAKE WORD'
        : voiceOnly && voice.state === 'disabled'
          ? 'VOICE DISABLED'
          : STATUS_TEXT[effectiveState];
  const isWorking =
    isTranscribing ||
    effectiveState === 'listening' ||
    effectiveState === 'thinking' ||
    effectiveState === 'executing' ||
    effectiveState === 'speaking';

  const accent =
    micOverloaded || effectiveState === 'error'
      ? '#ff4444'
      : effectiveState === 'awaiting_approval'
        ? '#f59e0b'
        : 'var(--vision-accent)';

  const verified = integrity?.verified === true;
  const micListening = (effectiveState === 'listening' || wakeListening) && !voice.muted;
  const animate = isWorking && !reducedMotion;

  return (
    <div
      className={`relative flex-1 min-h-0 flex flex-col items-center justify-center select-none overflow-hidden px-6 ${
        a11yMode ? 'a11y-high-contrast' : ''
      }`}
    >
      {/* Subtle ambient radial halo reacting to AI activity */}
      {!reducedMotion && (
        <div
          className={`pointer-events-none absolute w-[540px] h-[540px] rounded-full blur-3xl transition-all duration-700 ${
            isWorking ? 'opacity-45 scale-110' : 'opacity-20 scale-95'
          }`}
          style={{ background: `radial-gradient(circle, ${accent} 0%, transparent 68%)` }}
        />
      )}

      {/* Clear Microphone Privacy Indicator */}
      <button
        onClick={onToggleMute}
        aria-label={voice.muted ? 'Microphone muted. Click to unmute.' : 'Microphone active. Click to mute.'}
        aria-pressed={voice.muted}
        className={`mb-4 px-3.5 py-1.5 rounded-full border backdrop-blur-md text-[11px] font-mono tracking-widest flex items-center gap-2 transition focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 ${
          voice.muted
            ? 'border-amber-400/50 bg-amber-500/15 text-amber-200'
            : micOverloaded
              ? 'border-amber-400/50 bg-amber-500/15 text-amber-200'
            : micListening
              ? 'border-rose-400/75 bg-rose-500/20 text-rose-100'
              : 'border-emerald-400/45 bg-emerald-500/15 text-emerald-200'
        }`}
      >
        {voice.muted ? <MicOff className="w-3.5 h-3.5" /> : <Mic className="w-3.5 h-3.5" />}
        <span>{voice.muted ? 'MIC MUTED' : voice.state === 'muted' ? 'MIC PAUSED' : micOverloaded ? 'MIC OVERLOADED' : isTranscribing ? 'MIC PROCESSING' : micListening ? 'MIC LISTENING' : voice.audio_available ? 'MIC READY' : 'MIC OFFLINE'}</span>
        {!voice.muted && voice.audio_available && (
          <span
            className={`w-2 h-2 rounded-full ${micListening ? 'bg-rose-400' : 'bg-emerald-400'} ${
              micListening && animate ? 'animate-ping' : ''
            }`}
          />
        )}
      </button>

      {/* Concentric Vision Core Orb (NO raw response text by default) */}
      <div className="relative w-64 h-64 sm:w-72 sm:h-72 flex items-center justify-center" aria-hidden="true">
        <svg viewBox="0 0 280 280" className="w-full h-full">
          <defs>
            <radialGradient id="jarvisCoreGlow" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor={accent} stopOpacity={isWorking ? '0.95' : '0.65'} />
              <stop offset="40%" stopColor={accent} stopOpacity={isWorking ? '0.32' : '0.16'} />
              <stop offset="100%" stopColor={accent} stopOpacity="0" />
            </radialGradient>
          </defs>
          <g stroke={accent} strokeWidth="1" opacity=".35">
            <path d="M10 54 V10 H54 M226 10 H270 V54 M270 226 V270 H226 M54 270 H10 V226" fill="none" />
            <path d="M140 2 V16 M140 264 V278 M2 140 H16 M264 140 H278" />
            {Array.from({ length: 24 }, (_, i) => {
              const a = i * Math.PI / 12;
              return <line key={i} x1={140 + 126 * Math.cos(a)} y1={140 + 126 * Math.sin(a)}
                x2={140 + 133 * Math.cos(a)} y2={140 + 133 * Math.sin(a)} />;
            })}
          </g>
          <circle cx="140" cy="140" r="126" fill="url(#jarvisCoreGlow)" className={animate ? 'orb-pulse' : ''} />
          <circle
            cx="140"
            cy="140"
            r="118"
            fill="none"
            stroke={accent}
            strokeOpacity={a11yMode ? '0.65' : '0.28'}
            strokeWidth={a11yMode ? '2.5' : '1.5'}
            strokeDasharray="6 10 2 10"
            className={animate ? 'orb-spin-fast' : ''}
          />
          <circle
            cx="140"
            cy="140"
            r="98"
            fill="none"
            stroke={accent}
            strokeOpacity={a11yMode ? '0.88' : '0.58'}
            strokeWidth="2.5"
            strokeDasharray="64 26 24 26"
            className={animate ? 'orb-spin-rev-fast' : ''}
          />
          <circle
            cx="140"
            cy="140"
            r="76"
            fill="none"
            stroke={accent}
            strokeOpacity="0.78"
            strokeWidth="1.5"
            strokeDasharray="18 12"
            className={animate ? 'orb-spin-fast' : ''}
          />
          <polygon
            points="140,86 187,113 187,167 140,194 93,167 93,113"
            fill="rgba(14, 14, 22, 0.85)"
            stroke={accent}
            strokeWidth="2.2"
            className={animate ? 'orb-pulse' : ''}
          />
          <circle cx="140" cy="140" r="30" fill={accent} fillOpacity={isWorking ? '0.32' : '0.16'} stroke={accent} strokeWidth="2" className={animate ? 'orb-pulse' : ''} />
          <path d="M122 126 L140 157 L158 126 M130 126 L140 144 L150 126" stroke={isWorking ? '#fff1f2' : accent}
            strokeWidth="2.5" fill="none" strokeLinejoin="round" />
        </svg>
      </div>

      {/* Reactive equalizer waveform */}
      <div className="mt-1 h-7 flex items-center justify-center gap-1.5" aria-hidden="true">
        {WAVE_BARS.map((baseH, idx) => (
          <span
            key={idx}
            className={`w-1 rounded-full transition-all duration-300 ${animate ? 'jarvis-bar-active' : 'opacity-30'}`}
            style={{
              height: isWorking ? `${Math.max(10, Math.round(baseH * 0.48))}px` : '4px',
              background: accent,
              animationDelay: `${idx * 75}ms`,
            }}
          />
        ))}
      </div>

      {/* Accessible live status label */}
      <div className="mt-3 flex flex-col items-center gap-2" role="status" aria-live="polite">
        <div
          className={`flex items-center gap-2.5 font-mono tracking-[0.28em] font-semibold ${a11yMode ? 'text-base' : 'text-sm'}`}
          style={{ color: accent }}
        >
          <span className={`w-2 h-2 rounded-full ${animate ? 'animate-ping' : ''}`} style={{ background: accent }} />
          <span>{statusText}</span>
        </div>

        {activeTool && isWorking && (
          <div className="px-3 py-1 rounded-full border border-white/20 bg-black/55 backdrop-blur-md text-[11px] font-mono tracking-wider text-slate-100">
            {activeTool}
          </div>
        )}

        {(state === 'thinking' || state === 'executing' || state === 'awaiting_approval') && (
          <button
            onClick={onCancel}
            aria-label="Stop current AI task"
            className="mt-1 px-4 py-1.5 rounded-full text-[11px] font-mono tracking-widest border border-white/20 bg-white/10 hover:bg-white/20 text-white transition focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
          >
            STOP
          </button>
        )}

        {voiceOnly && voice.message && (
          <p className="max-w-md text-center text-xs text-amber-100">{voice.message}</p>
        )}
        {(state === 'thinking' || state === 'executing' || state === 'awaiting_approval') && (
          <p className="text-xs text-slate-300 text-center max-w-sm">
            {voice.muted ? 'Microphone paused.' : 'Say “Hey Vision, stop current task” to interrupt, or add your next command.'}
          </p>
        )}
        {!isWorking && !micOverloaded && effectiveState === 'idle' && voice.state !== 'disabled' && voice.state !== 'muted' && (
          <p className={`font-mono tracking-wider text-slate-300 ${a11yMode ? 'text-sm' : 'text-xs'}`}>
            Say <span className="text-rose-400">"Hey Vision"</span> or <span className="text-rose-400">"Vision"</span> · Ctrl+Alt+Space
          </p>
        )}
      </div>

      {/* Optional Conversation Transcript (OFF by default — preserves pure ambient Jarvis mode) */}
      {(showTranscript || a11yMode) && messages.length > 0 && (
        <div
          role="log"
          aria-label="Conversation transcript"
          className="mt-4 w-full max-w-lg max-h-36 overflow-y-auto rounded-2xl border border-white/20 bg-black/65 backdrop-blur-md p-3 space-y-1.5 text-left"
        >
          {messages.slice(-6).map((m) => (
            <div key={m.id} className={`${a11yMode ? 'text-sm' : 'text-xs'} leading-snug`}>
              <span className={`font-mono font-semibold mr-2 ${m.role === 'user' ? 'text-sky-300' : 'text-rose-300'}`}>
                {m.role === 'user' ? 'YOU:' : 'VISION:'}
              </span>
              <span className="text-slate-100">{m.text}</span>
            </div>
          ))}
        </div>
      )}

      {/* Ambient controls */}
      <div className="mt-6 flex flex-wrap items-center justify-center gap-2 text-xs font-mono">
        <button
          onClick={() => setShowTranscript((v) => !v)}
          aria-pressed={showTranscript}
          className={`px-3 py-2 rounded-xl border transition flex items-center gap-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 ${
            showTranscript ? 'border-rose-400/60 bg-rose-500/20 text-white' : 'border-white/15 bg-black/35 hover:bg-white/10 text-slate-200'
          }`}
        >
          <MessageSquareText className="w-3.5 h-3.5" />
          Transcript
        </button>
        <button
          onClick={onToggleA11y}
          aria-pressed={a11yMode}
          aria-label="Toggle high-contrast accessibility mode"
          className={`px-3 py-2 rounded-xl border transition flex items-center gap-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 ${
            a11yMode ? 'border-amber-400/70 bg-amber-500/20 text-amber-100' : 'border-white/15 bg-black/35 hover:bg-white/10 text-slate-200'
          }`}
        >
          <Accessibility className="w-3.5 h-3.5" />
          A11y
        </button>
        <button
          onClick={onToggleReducedMotion}
          aria-pressed={reducedMotion}
          aria-label="Toggle reduced motion for low-end hardware"
          className={`px-3 py-2 rounded-xl border transition flex items-center gap-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 ${
            reducedMotion ? 'border-emerald-400/70 bg-emerald-500/20 text-emerald-100' : 'border-white/15 bg-black/35 hover:bg-white/10 text-slate-200'
          }`}
        >
          <Gauge className="w-3.5 h-3.5" />
          Motion
        </button>
        <button
          onClick={onOpenConsole}
          className="px-3 py-2 rounded-xl border border-white/15 bg-black/35 hover:bg-white/10 text-slate-200 transition flex items-center gap-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
        >
          <Terminal className="w-3.5 h-3.5" />
          Console
        </button>
        <button
          onClick={onOpenTerminal}
          className="px-3 py-2 rounded-xl border border-white/15 bg-black/35 hover:bg-white/10 text-slate-200 transition focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
        >
          Shell
        </button>
        <button
          onClick={onOpenSettings}
          aria-label="Open system and accessibility settings"
          className="px-3 py-2 rounded-xl border border-white/15 bg-black/35 hover:bg-white/10 text-slate-200 transition flex items-center gap-1.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400"
        >
          <SlidersHorizontal className="w-3.5 h-3.5" />
          System
        </button>
      </div>

      {/* Subtle sealed integrity & creator signature (no engine/model names exposed) */}
      <div className="mt-5 flex items-center gap-3 text-[10px] font-mono tracking-[0.18em] text-slate-400">
        <span className={`flex items-center gap-1 ${verified ? 'text-emerald-400' : 'text-rose-400'}`}>
          {verified ? <ShieldCheck className="w-3 h-3" /> : <Lock className="w-3 h-3" />}
          {verified ? 'SEALED' : 'LOCKED'}
        </span>
        <span>·</span>
        <span>VISION OS v0.1</span>
      </div>
    </div>
  );
};
