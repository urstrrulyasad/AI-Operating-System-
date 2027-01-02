import React, { useLayoutEffect, useRef } from 'react';
import { ShieldAlert, ShieldCheck, Check, X, Square } from 'lucide-react';
import type { PendingApproval } from '../types';

interface Props {
  approval: PendingApproval | null;
  onResolve: (id: string, approved: boolean) => void;
  onCancel: () => void;
}

export const ApprovalModal: React.FC<Props> = ({ approval, onResolve, onCancel }) => {
  const dialogRef = useRef<HTMLDivElement>(null);
  const approvalId = approval?.approval_id;
  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!approvalId || !dialog) return;
    const previous = document.activeElement;
    // Focus the neutral dialog before paint. A quick Enter must never
    // activate an approval button or the Stop control on arrival.
    dialog.focus({preventScroll:true});
    const keepFocus = (event: FocusEvent) => {
      if (event.target instanceof Node && !dialog.contains(event.target))
        dialog.focus({preventScroll:true});
    };
    const trapTab = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return;
      const buttons = [...dialog.querySelectorAll<HTMLButtonElement>('button:not([disabled])')];
      if (!buttons.length) { event.preventDefault(); return; }
      const first = buttons[0], last = buttons[buttons.length - 1];
      const current = document.activeElement;
      const outside = !current || !dialog.contains(current) || current === dialog;
      if (event.shiftKey && (outside || current === first)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (outside || current === last)) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('focusin', keepFocus);
    document.addEventListener('keydown', trapTab, true);
    return () => {
      document.removeEventListener('focusin', keepFocus);
      document.removeEventListener('keydown', trapTab, true);
      if (previous instanceof HTMLElement && previous.isConnected && !previous.matches(':disabled')) {
        previous.focus({preventScroll:true});
      }
    };
  }, [approvalId]);
  if (!approval) return null;

  return (
    <div ref={dialogRef} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby="approval-title"
         className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="hud-panel max-w-lg w-full rounded-2xl p-6 border-amber-500/60 shadow-2xl">
        <div className="flex items-center gap-3 text-amber-400 mb-3">
          <ShieldAlert className="w-6 h-6" />
          <div>
            <h2 id="approval-title" className="text-sm font-mono tracking-widest uppercase">Confirmation Required</h2>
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

        <div className="flex flex-wrap items-center justify-end gap-3">
          {/* The modal covers the command deck's Stop control. Keep the same
              explicit task cancellation available without implying approval. */}
          <button type="button" onClick={onCancel}
            className="mr-auto flex items-center gap-1.5 px-4 py-2 rounded-lg border border-amber-500/60 text-amber-200 hover:bg-white/5 text-xs font-mono">
            <Square className="w-4 h-4" /> Stop task
          </button>
          <button type="button"
            onClick={() => onResolve(approval.approval_id, false)}
            className="flex items-center gap-1.5 px-4 py-2 rounded-lg border border-white/15 bg-white/5 hover:bg-white/10 text-xs font-mono transition"
          >
            <X className="w-4 h-4" /> Deny
          </button>
          <button type="button"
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
