import React from 'react';
import { ShieldAlert, ShieldCheck, Check, X } from 'lucide-react';
import type { PendingApproval } from '../types';

interface Props {
  approval: PendingApproval | null;
  onResolve: (id: string, approved: boolean) => void;
}

export const ApprovalModal: React.FC<Props> = ({ approval, onResolve }) => {
  if (!approval) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="hud-panel max-w-lg w-full rounded-2xl p-6 border-amber-500/60 shadow-2xl">
        <div className="flex items-center gap-3 text-amber-400 mb-3">
          <ShieldAlert className="w-6 h-6" />
          <div>
            <h2 className="text-sm font-mono tracking-widest uppercase">Confirmation Required</h2>
            <p className="text-xs text-slate-400">{approval.reason}</p>
          </div>
        </div>

        <div className="bg-black/60 border border-white/10 rounded-xl p-3 font-mono text-xs text-amber-200 break-all mb-4">
          {approval.preview}
        </div>

        <div className="flex items-center justify-between text-xs text-slate-400 mb-5 font-mono">
          <span>tool: {approval.tool_name}</span>
          <span className="flex items-center gap-1 text-emerald-400">
            <ShieldCheck className="w-3.5 h-3.5" /> Safety Gate Active
          </span>
        </div>

        <div className="flex items-center justify-end gap-3">
          <button
            onClick={() => onResolve(approval.approval_id, false)}
            className="flex items-center gap-1.5 px-4 py-2 rounded-lg border border-white/15 bg-white/5 hover:bg-white/10 text-xs font-mono transition"
          >
            <X className="w-4 h-4" /> Deny
          </button>
          <button
            onClick={() => onResolve(approval.approval_id, true)}
            className="flex items-center gap-1.5 px-4 py-2 rounded-lg bg-amber-500 hover:bg-amber-400 text-black font-semibold text-xs font-mono transition"
          >
            <Check className="w-4 h-4" /> Approve Action
          </button>
        </div>
      </div>
    </div>
  );
};
