import React from 'react';
import { Bell, ShieldCheck, ShieldAlert } from 'lucide-react';
import type { AuditEntry, ReminderItem } from '../types';

interface Props {
  reminders: ReminderItem[];
  audit: AuditEntry[];
  auditValid: boolean;
}

export const TaskTimeline: React.FC<Props> = ({ reminders, audit, auditValid }) => (
  <aside className="w-64 shrink-0 flex flex-col gap-3 min-h-0">
    <div className="hud-panel rounded-2xl p-3.5 space-y-2">
      <div className="flex items-center justify-between text-[10px] font-mono tracking-[0.2em] text-slate-400 uppercase">
        <span className="flex items-center gap-1.5">
          <Bell className="w-3.5 h-3.5" /> Reminders
        </span>
        <span>{reminders.length}</span>
      </div>
      {reminders.length === 0 ? (
        <div className="text-xs text-slate-500 font-mono">No pending tasks.</div>
      ) : (
        <ul className="space-y-1.5 max-h-36 overflow-y-auto">
          {reminders.map((r) => (
            <li key={r.id} className="text-xs bg-white/5 border border-white/10 rounded-lg px-2.5 py-1.5">
              <div className="text-slate-100 truncate">{r.title}</div>
              <div className="text-[10px] font-mono text-slate-400">{new Date(r.due_at * 1000).toLocaleTimeString()}</div>
            </li>
          ))}
        </ul>
      )}
    </div>

    <div className="hud-panel rounded-2xl p-3.5 flex-1 min-h-0 flex flex-col gap-2">
      <div className="flex items-center justify-between text-[10px] font-mono tracking-[0.2em] text-slate-400 uppercase">
        <span>Audit Chain</span>
        <span className={`flex items-center gap-1 ${auditValid ? 'text-emerald-400' : 'text-red-400'}`}>
          {auditValid ? <ShieldCheck className="w-3.5 h-3.5" /> : <ShieldAlert className="w-3.5 h-3.5" />}
          {auditValid ? 'OK' : 'BROKEN'}
        </span>
      </div>
      <div className="overflow-y-auto space-y-1.5 flex-1 pr-1">
        {audit.map((a) => (
          <div key={a.id} className="text-[10px] font-mono bg-black/35 border border-white/5 rounded-lg px-2 py-1.5">
            <div className="flex justify-between text-slate-200">
              <span>{a.tool_name || a.event_type}</span>
              <span className="text-slate-400">{a.decision || '-'}</span>
            </div>
            <div className="text-slate-500 truncate">{a.entry_hash.slice(0, 12)}</div>
          </div>
        ))}
      </div>
    </div>
  </aside>
);
