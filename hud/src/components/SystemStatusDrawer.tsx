import React from 'react';
import { Lock, Palette, X } from 'lucide-react';
import type { HudTheme, IntegrityReport } from '../types';

interface Props {
  open: boolean;
  theme: HudTheme;
  integrity: IntegrityReport | null;
  onThemeChange: (t: HudTheme) => void;
  onClose: () => void;
}

export const SystemStatusDrawer: React.FC<Props> = ({ open, theme, integrity, onThemeChange, onClose }) => {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/50 backdrop-blur-xs">
      <div className="w-80 h-full hud-panel border-l border-[var(--vision-border)] p-5 flex flex-col gap-5">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-mono tracking-[0.2em] uppercase">System &amp; Theme</h2>
          <button onClick={onClose} className="text-slate-400 hover:text-white">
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
              Jarvis Cyan
            </button>
          </div>
        </div>

        <div className="space-y-2 border-t border-white/10 pt-4">
          <div className="flex items-center gap-1.5 text-[11px] font-mono text-slate-400 uppercase">
            <Lock className="w-3.5 h-3.5" /> Sealed OS Integrity
          </div>
          <div className="text-xs font-mono space-y-1 text-slate-300 bg-black/40 border border-white/10 rounded-xl p-3">
            <div>Status: {integrity?.verified ? 'VERIFIED' : 'FAILED'}</div>
            <div>Mode: {integrity?.mode || 'unknown'}</div>
            <div>Checked files: {integrity?.checked_count ?? 0}</div>
            <div>Model SHA-256: {integrity?.model_sha256_short || '-'}</div>
          </div>
          <p className="text-[11px] text-slate-400 leading-relaxed">
            The LLM, voice models, prompts, and safety policy are locked inside the read-only OS image and cannot be modified at runtime.
          </p>
        </div>
      </div>
    </div>
  );
};
