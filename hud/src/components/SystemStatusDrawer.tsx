import React from 'react';
import { Accessibility, Gauge, Lock, Palette, X } from 'lucide-react';
import type { HudTheme, IntegrityReport } from '../types';

interface Props {
  open: boolean;
  theme: HudTheme;
  reducedMotion: boolean;
  a11yMode: boolean;
  integrity: IntegrityReport | null;
  onThemeChange: (t: HudTheme) => void;
  onToggleReducedMotion: () => void;
  onToggleA11y: () => void;
  onClose: () => void;
}

export const SystemStatusDrawer: React.FC<Props> = ({
  open,
  theme,
  reducedMotion,
  a11yMode,
  integrity,
  onThemeChange,
  onToggleReducedMotion,
  onToggleA11y,
  onClose,
}) => {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/50 backdrop-blur-xs" role="dialog" aria-label="System settings">
      <div className="w-80 h-full hud-panel border-l border-[var(--vision-border)] p-5 flex flex-col gap-5">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-mono tracking-[0.2em] uppercase">System &amp; Accessibility</h2>
          <button onClick={onClose} aria-label="Close system drawer" className="text-slate-400 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 rounded">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="space-y-2">
          <div className="flex items-center gap-1.5 text-[11px] font-mono text-slate-400 uppercase">
            <Palette className="w-3.5 h-3.5" /> HUD Theme
          </div>
          <div className="grid grid-cols-2 gap-2">
            <button
              onClick={() => onThemeChange('vision-crimson')}
              className={`px-3 py-2 rounded-lg text-xs font-mono border ${
                theme === 'vision-crimson' ? 'border-[#ff2e43] bg-[#ff2e43]/20 text-white' : 'border-white/10 text-slate-400'
              }`}
            >
              Vision Crimson
            </button>
            <button
              onClick={() => onThemeChange('jarvis-cyan')}
              className={`px-3 py-2 rounded-lg text-xs font-mono border ${
                theme === 'jarvis-cyan' ? 'border-[#00e5ff] bg-[#00e5ff]/20 text-white' : 'border-white/10 text-slate-400'
              }`}
            >
              Vision Cyan
            </button>
          </div>
        </div>

        <div className="space-y-2 border-t border-white/10 pt-4">
          <button
            onClick={onToggleReducedMotion}
            aria-pressed={reducedMotion}
            className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl border text-xs font-mono transition ${
              reducedMotion ? 'border-emerald-400/60 bg-emerald-500/15 text-emerald-100' : 'border-white/10 bg-white/5 text-slate-300'
            }`}
          >
            <span className="flex items-center gap-2">
              <Gauge className="w-3.5 h-3.5" /> Reduced Motion
            </span>
            <span>{reducedMotion ? 'ON' : 'OFF'}</span>
          </button>

          <button
            onClick={onToggleA11y}
            aria-pressed={a11yMode}
            className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl border text-xs font-mono transition ${
              a11yMode ? 'border-amber-400/70 bg-amber-500/15 text-amber-100' : 'border-white/10 bg-white/5 text-slate-300'
            }`}
          >
            <span className="flex items-center gap-2">
              <Accessibility className="w-3.5 h-3.5" /> Accessibility Mode
            </span>
            <span>{a11yMode ? 'ON' : 'OFF'}</span>
          </button>
        </div>

        <div className="space-y-2 border-t border-white/10 pt-4">
          <div className="flex items-center gap-1.5 text-[11px] font-mono text-slate-400 uppercase">
            <Lock className="w-3.5 h-3.5" /> Sealed OS Integrity
          </div>
          <div className="text-xs font-mono space-y-1 text-slate-300 bg-black/40 border border-white/10 rounded-xl p-3">
            <div>Status: {integrity?.verified ? 'VERIFIED' : 'FAILED'}</div>
            <div>Mode: {integrity?.mode || 'unknown'}</div>
            <div>Checked files: {integrity?.checked_count ?? 0}</div>
            <div>Engine: Vision Core (Sealed)</div>
          </div>
          <p className="text-[11px] text-slate-400 leading-relaxed">
            The Vision Core engine, voice stack, and safety policy are locked inside the read-only OS image and cannot be modified at runtime.
          </p>
        </div>

        <div className="mt-auto border-t border-white/10 pt-3 text-[11px] font-mono text-slate-400">
          Vision OS v0.1 · Built by <span className="text-rose-400 font-semibold">Ansar Shaikh</span>
        </div>
      </div>
    </div>
  );
};
