import React from 'react';
import type { AgentState } from '../types';

interface Props {
  state: AgentState;
  activeTool: string | null;
}

const STATE_LABEL: Record<AgentState, string> = {
  idle: 'STANDBY',
  listening: 'LISTENING',
  thinking: 'REASONING',
  executing: 'EXECUTING',
  awaiting_approval: 'AWAITING APPROVAL',
  speaking: 'SPEAKING',
  error: 'LOCKED / ALERT',
};

export const CoreOrb: React.FC<Props> = ({ state, activeTool }) => {
  const isActive = state === 'thinking' || state === 'executing' || state === 'listening' || state === 'speaking';
  const color = state === 'error' ? '#ff4444' : state === 'awaiting_approval' ? '#f59e0b' : 'var(--vision-accent)';

  return (
    <div className="flex flex-col items-center justify-center py-2">
      <div className="relative w-32 h-32 flex items-center justify-center">
        <svg viewBox="0 0 160 160" className="w-full h-full">
          <defs>
            <radialGradient id="coreGlow" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor={color} stopOpacity="0.95" />
              <stop offset="45%" stopColor={color} stopOpacity="0.28" />
              <stop offset="100%" stopColor={color} stopOpacity="0" />
            </radialGradient>
          </defs>
          <circle cx="80" cy="80" r="68" fill="url(#coreGlow)" className={isActive ? 'orb-pulse' : ''} />
          <circle
            cx="80"
            cy="80"
            r="60"
            fill="none"
            stroke={color}
            strokeOpacity="0.35"
            strokeWidth="1.5"
            strokeDasharray="10 8 3 8"
            className={isActive ? 'orb-spin-fast' : 'orb-spin'}
          />
          <circle
            cx="80"
            cy="80"
            r="46"
            fill="none"
            stroke={color}
            strokeOpacity="0.65"
            strokeWidth="2"
            strokeDasharray="42 18"
            className="orb-spin-rev"
          />
          <circle cx="80" cy="80" r="26" fill={color} fillOpacity="0.2" stroke={color} strokeWidth="2" className="orb-pulse" />
          <circle cx="80" cy="80" r="10" fill={color} />
        </svg>
      </div>
      <div className="mt-1 flex items-center gap-2 text-xs font-mono tracking-[0.22em]" style={{ color }}>
        <span className={`inline-block w-2 h-2 rounded-full ${isActive ? 'animate-ping' : ''}`} style={{ background: color }} />
        <span>{STATE_LABEL[state]}</span>
      </div>
      {activeTool && (
        <div className="mt-0.5 text-[11px] font-mono text-slate-400">
          tool: <span className="text-slate-200">{activeTool}</span>
        </div>
      )}
    </div>
  );
};
