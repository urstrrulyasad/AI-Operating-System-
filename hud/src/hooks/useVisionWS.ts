import { useCallback, useEffect, useRef, useState } from 'react';
import type {
  AgentState,
  AuditEntry,
  ChatEntry,
  HudTheme,
  IntegrityReport,
  PendingApproval,
  ReminderItem,
  SystemStats,
  ToolStep,
  VoiceStatus,
} from '../types';

export function useVisionWS() {
  const wsRef = useRef<WebSocket | null>(null);
  const [connected, setConnected] = useState(false);
  const [agentState, setAgentState] = useState<AgentState>('idle');
  const [activeTool, setActiveTool] = useState<string | null>(null);
  const [modelId, setModelId] = useState('Vision Core Engine');
  const [llmOnline, setLlmOnline] = useState(false);
  const [tokensPerSec, setTokensPerSec] = useState(0);
  const [integrity, setIntegrity] = useState<IntegrityReport | null>(null);
  const [voice, setVoice] = useState<VoiceStatus>({
    enabled: true,
    state: 'idle',
    wake_word: 'hey vision',
    audio_available: false,
    muted: false,
  });
  const [stats, setStats] = useState<SystemStats | null>(null);
  const [messages, setMessages] = useState<ChatEntry[]>([
    {
      id: 'boot',
      role: 'system',
      text: 'Connecting to Vision Core.',
      ts: Date.now(),
    },
  ]);
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [reminders, setReminders] = useState<ReminderItem[]>([]);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [auditValid, setAuditValid] = useState(true);
  const [theme, setTheme] = useState<HudTheme>('jarvis-cyan');
  const [liveSteps, setLiveSteps] = useState<ToolStep[]>([]);
  const [taskOutcome, setTaskOutcome] = useState('idle');

  const refreshSidePanels = useCallback(async () => {
    try {
      const [statusRes, remRes, audRes] = await Promise.all([
        fetch('/api/status'),
        fetch('/api/reminders?status=pending'),
        fetch('/api/audit?limit=15'),
      ]);
      if (statusRes.ok) {
        const s = await statusRes.json();
        setModelId('Vision Core Engine');
        setLlmOnline(Boolean(s.model.online));
        setIntegrity(s.integrity);
        setVoice(s.voice);
        setStats(s.stats);
        setAuditValid(Boolean(s.audit_chain_valid));
      }
      if (remRes.ok) {
        const r = await remRes.json();
        setReminders(r.reminders || []);
      }
      if (audRes.ok) {
        const a = await audRes.json();
        setAudit(a.entries || []);
        setAuditValid(Boolean(a.chain_valid));
      }
    } catch {
      // Daemon may still be starting up.
    }
  }, []);

  useEffect(() => {
    let closed = false;
    let timer: number | undefined;

    const connect = () => {
      if (closed) return;
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const ws = new WebSocket(`${proto}://${window.location.host}/ws`);
      wsRef.current = ws;

      ws.onopen = () => {
        setConnected(true);
        refreshSidePanels();
      };

      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          switch (msg.type) {
            case 'hello':
              setModelId('Vision Core Engine');
              setIntegrity(msg.integrity);
              setVoice(msg.voice);
              if (msg.hud_theme === 'jarvis-cyan' || msg.hud_theme === 'vision-crimson') {
                setTheme(msg.hud_theme);
              }
              if (msg.task_progress && typeof msg.task_progress === 'object') {
                const p = msg.task_progress;
                setAgentState(p.state || 'idle');
                setActiveTool(p.tool || null);
                setTaskOutcome(p.outcome || 'idle');
                setLiveSteps(Array.isArray(p.steps) ? p.steps : []);
                if (Number(p.tokens_per_sec) > 0) setTokensPerSec(Number(p.tokens_per_sec));
                setMessages([
                  ...(p.request ? [{id:'restored-request',role:'user' as const,text:String(p.request),ts:Number(p.started_at||0)*1000}] : []),
                  ...(p.reply ? [{id:'restored-reply',role:'assistant' as const,text:String(p.reply),ts:Number(p.finished_at||0)*1000}] : []),
                ]);
              }
              if (Array.isArray(msg.pending_approvals)) {
                setApprovals(msg.pending_approvals);
              }
              break;
            case 'state':
              setAgentState(msg.state as AgentState);
              setActiveTool(msg.tool || null);
              break;
            case 'telemetry':
              setStats(msg.stats);
              break;
            case 'voice_state':
              setVoice((prev) => ({
                ...prev,
                state: msg.state ?? prev.state,
                message: typeof msg.message === 'string' ? msg.message : null,
                muted: typeof msg.muted === 'boolean' ? msg.muted : prev.muted,
                audio_available: typeof msg.audio_available === 'boolean' ? msg.audio_available : msg.state === 'audio_unavailable' ? false : prev.audio_available,
              }));
              break;
            case 'user_message':
              setLiveSteps([]);
              setTaskOutcome('running');
              setMessages((prev) => [...prev.slice(-99),
                {
                  id: `u-${Date.now()}-${Math.random()}`,
                  role: 'user',
                  text: msg.text,
                  source: msg.source,
                  ts: Date.now(),
                },
              ]);
              break;
            case 'tool_event':
              setLiveSteps((prev) => [...prev.slice(-23), msg.event as ToolStep]);
              break;
            case 'reply':
              setTaskOutcome(String(msg.task_status || 'answered'));
              if (Number(msg.tokens_per_sec) > 0) setTokensPerSec(Number(msg.tokens_per_sec));
              setMessages((prev) => [...prev.slice(-99),
                {
                  id: `a-${Date.now()}-${Math.random()}`,
                  role: 'assistant',
                  text: msg.text,
                  tokensPerSec: Number(msg.tokens_per_sec || 0),
                  steps: (msg.steps || []) as ToolStep[],
                  ts: Date.now(),
                },
              ]);
              // Retain the completed steps until the next request.
              refreshSidePanels();
              break;
            case 'approval_request':
              setApprovals((prev) => [...prev, msg.approval as PendingApproval]);
              break;
            case 'approval_resolved':
              setApprovals((prev) => prev.filter((a) => a.approval_id !== msg.approval_id));
              break;
            case 'reminder':
              setMessages((prev) => [...prev.slice(-99),
                {
                  id: `rem-${Date.now()}`,
                  role: 'system',
                  text: `Reminder: ${msg.reminder.title}`,
                  ts: Date.now(),
                },
              ]);
              refreshSidePanels();
              break;
            case 'integrity_alert':
              setIntegrity(msg.report);
              setMessages((prev) => [...prev.slice(-99),
                {
                  id: `int-${Date.now()}`,
                  role: 'system',
                  text: 'ALERT: Sealed OS pack integrity check failed. Execution locked.',
                  ts: Date.now(),
                },
              ]);
              break;
            case 'error':
              setMessages((prev) => [...prev.slice(-99),
                { id: `err-${Date.now()}`, role: 'system', text: msg.message, ts: Date.now() },
              ]);
              break;
          }
        } catch {
          // Ignore malformed event.
        }
      };

      ws.onclose = () => {
        setConnected(false);
        wsRef.current = null;
        if (!closed) {
          timer = window.setTimeout(connect, 2000);
        }
      };
    };

    connect();
    const poll = window.setInterval(refreshSidePanels, 15000);
    return () => {
      closed = true;
      if (timer) window.clearTimeout(timer);
      window.clearInterval(poll);
      wsRef.current?.close();
    };
  }, [refreshSidePanels]);

  const sendPrompt = useCallback((text: string, source: 'text' | 'voice' = 'text') => {
    const trimmed = text.trim();
    if (!trimmed) return;
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'ask', text: trimmed, source }));
    } else {
      fetch('/api/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: trimmed, source }),
      });
    }
  }, []);

  const resolveApproval = useCallback((approvalId: string, approved: boolean) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'approval', approval_id: approvalId, approved }));
    } else {
      fetch(`/api/approvals/${approvalId}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ approved }),
      });
    }
    setApprovals((prev) => prev.filter((a) => a.approval_id !== approvalId));
  }, []);

  const cancelTask = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'cancel' }));
    } else {
      fetch('/api/cancel', { method: 'POST' });
    }
  }, []);

  const toggleMute = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'voice_mute', muted: !voice.muted }));
    }
  }, [voice.muted]);

  return {
    connected,
    agentState,
    activeTool,
    modelId,
    llmOnline,
    tokensPerSec,
    integrity,
    voice,
    stats,
    messages,
    liveSteps,
    taskOutcome,
    approvals,
    reminders,
    audit,
    auditValid,
    theme,
    setTheme,
    sendPrompt,
    resolveApproval,
    cancelTask,
    toggleMute,
    refreshSidePanels,
  };
}
