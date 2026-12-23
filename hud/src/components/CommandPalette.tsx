import React, { useEffect, useRef, useState } from 'react';
import { Mic, MicOff, Send, Square, ShieldCheck, ShieldBan, AlertTriangle } from 'lucide-react';
import type { AgentState, ChatEntry, ToolStep, VoiceStatus } from '../types';

interface Props {
  messages: ChatEntry[];
  liveSteps: ToolStep[];
  agentState: AgentState;
  voice: VoiceStatus;
  integrityLocked?: boolean;
  onSend: (text: string) => void;
  onCancel: () => void;
  onToggleMute: () => void;
}

const StepBadge: React.FC<{ step: ToolStep }> = ({ step }) => {
  const tone =
    step.tier === 'blocked'
      ? 'border-red-500/50 bg-red-500/10 text-red-300'
      : step.tier === 'confirm'
      ? 'border-amber-500/50 bg-amber-500/10 text-amber-300'
      : 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300';
  const Icon = step.tier === 'blocked' ? ShieldBan : step.tier === 'confirm' ? AlertTriangle : ShieldCheck;

  return (
    <div className={`rounded-lg border px-2.5 py-1.5 text-[11px] font-mono ${tone}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5">
          <Icon className="w-3.5 h-3.5" />
          <strong>{step.tool}</strong>
        </span>
        <span className="uppercase tracking-wider opacity-80">
          {step.tier} · {step.status}
        </span>
      </div>
      {step.thought && <div className="mt-0.5 text-[10px] opacity-75">{step.thought}</div>}
      {step.reason && <div className="mt-0.5 text-[10px]">{step.reason}</div>}
    </div>
  );
};

export const CommandPalette: React.FC<Props> = ({
  messages,
  liveSteps,
  agentState,
  voice,
  integrityLocked = false,
  onSend,
  onCancel,
  onToggleMute,
}) => {
  const [input, setInput] = useState('');
  const endRef = useRef<HTMLDivElement | null>(null);
  const busy = agentState === 'thinking' || agentState === 'executing';

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, liveSteps]);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (integrityLocked || !input.trim()) return;
    onSend(input);
    setInput('');
  };

  return (
    <div className="flex flex-col flex-1 min-h-0 hud-panel rounded-2xl overflow-hidden">
      <div className="flex-1 overflow-y-auto p-4 space-y-3 select-text">
        {messages.map((m) => (
          <div key={m.id} className={`flex flex-col ${m.role === 'user' ? 'items-end' : 'items-start'}`}>
            <div
              className={`max-w-[85%] rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed ${
                m.role === 'user'
                  ? 'bg-white/10 border border-white/15 text-white'
                  : m.role === 'system'
                  ? 'bg-black/40 border border-white/10 text-slate-300 text-xs font-mono'
                  : 'border text-slate-100'
              }`}
              style={
                m.role === 'assistant'
                  ? { background: 'var(--vision-accent-soft)', borderColor: 'var(--vision-border)' }
                  : undefined
              }
            >
              <div>{m.text}</div>
              {m.steps && m.steps.length > 0 && (
                <div className="mt-2 space-y-1.5">
                  {m.steps.map((s) => (
                    <StepBadge key={`${m.id}-${s.step}`} step={s} />
                  ))}
                </div>
              )}
              {m.tokensPerSec ? (
                <div className="mt-1.5 text-[10px] font-mono text-slate-400">{m.tokensPerSec.toFixed(1)} tok/s · local CPU</div>
              ) : null}
            </div>
          </div>
        ))}

        {liveSteps.length > 0 && (
          <div className="space-y-1.5 max-w-[85%]">
            {liveSteps.map((s) => (
              <StepBadge key={`live-${s.step}`} step={s} />
            ))}
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form onSubmit={submit} className="p-3 border-t border-white/10 bg-black/35 flex items-center gap-2">
        <button
          type="button"
          onClick={onToggleMute}
          title={voice.muted ? 'Unmute microphone' : 'Mute microphone'}
          className="p-2.5 rounded-xl border border-white/10 hover:bg-white/10 transition"
          style={{ color: voice.muted ? '#ef4444' : 'var(--vision-accent)' }}
        >
          {voice.muted ? <MicOff className="w-4 h-4" /> : <Mic className="w-4 h-4" />}
        </button>

        <input
          value={input}
          disabled={integrityLocked}
          onChange={(e) => setInput(e.target.value)}
          placeholder={
            integrityLocked
              ? 'Sealed OS pack integrity failed — AI execution locked.'
              : `Ask Vision or say "${voice.wake_word}" (Super+Space)...`
          }
          className="flex-1 bg-black/40 border border-white/10 rounded-xl px-3.5 py-2 text-sm text-white placeholder-slate-500 disabled:opacity-50 focus:outline-none focus:border-[var(--vision-accent)]"
        />

        {busy ? (
          <button
            type="button"
            onClick={onCancel}
            className="px-3.5 py-2 rounded-xl bg-amber-500/20 border border-amber-500/50 text-amber-300 text-xs font-mono flex items-center gap-1.5"
          >
            <Square className="w-3.5 h-3.5" /> Stop
          </button>
        ) : (
          <button
            type="submit"
            disabled={integrityLocked}
            className="px-3.5 py-2 rounded-xl text-black font-semibold text-xs font-mono flex items-center gap-1.5 transition hover:opacity-90 disabled:opacity-40"
            style={{ background: 'var(--vision-accent)' }}
          >
            <Send className="w-3.5 h-3.5" /> Send
          </button>
        )}
      </form>
    </div>
  );
};
