import { useCallback, useEffect, useRef, useState } from 'react';
import { activePlayback, activeInferenceTiming, activeDecodeRate } from '../types';
import type {
  AgentState,
  AuditEntry,
  ChatEntry,
  HudTheme,
  IntegrityReport,
  InferenceProgress,
  InferenceTiming,
  PendingApproval,
  ReminderItem,
  SystemStats,
  ToolStep,
  VoiceStatus,
} from '../types';

// Error events are daemon status notifications, never an invitation to
// display arbitrary internal exception or model text.
const visibleDaemonErrors = new Set([
  'Voice microphone is muted.',
  'Vision execution is locked.',
  'Vision is busy. Stop current task or try again shortly.',
  'Rate limit exceeded.',
  'Could not persist microphone privacy setting.',
  'Vision Core engine is currently offline.',
]);
const safeDaemonError = (message: unknown): string =>
  typeof message === 'string' && visibleDaemonErrors.has(message) ? message
    : 'Vision reported an error. Check task activity before retrying.';

type ReceiptNotice = { id: string | null; ttlMs: number };
const parseReceiptNotice = (value: unknown): ReceiptNotice | null => {
  if (!value || typeof value !== 'object') return null;
  const notice = value as {id?: unknown; ttl_ms?: unknown};
  return typeof notice.id === 'string' && /^[0-9a-f]{32}$/.test(notice.id)
    && typeof notice.ttl_ms === 'number' && Number.isSafeInteger(notice.ttl_ms)
    && notice.ttl_ms > 0 && notice.ttl_ms <= 600_000
    ? {id:notice.id, ttlMs:notice.ttl_ms} : null;
};

export function useVisionWS() {
  const wsRef = useRef<WebSocket | null>(null);
  // Only a socket that sent its initial daemon snapshot owns the controls.
  const session = useRef<WebSocket | null>(null);
  const pendingPoll = useRef<AbortController | null>(null);
  const playback = useRef<string | null>(null);
  const voiceRevision = useRef(0);
  const integrityRevision = useRef(0);
  const inferenceAllowed = useRef(false);
  const cancelled = useRef(false);
  const noticeSession = useRef<string | null>(null);
  const askReceipts = useRef(false);
  const pendingAsk = useRef<{id: string; socket: WebSocket; timer: number; resolve: (accepted: boolean) => void} | null>(null);
  const [askPending, setAskPending] = useState(false);
  const receiptNotices = useRef(false);
  const receiptNoticeRef = useRef<ReceiptNotice | null>(null);
  const receiptTimer = useRef<number | undefined>(undefined);
  const [receiptNotice, setReceiptNotice] = useState<ReceiptNotice | null>(null);
  const updateReceiptNotice = useCallback((notice: ReceiptNotice | null) => {
    window.clearTimeout(receiptTimer.current);
    receiptNoticeRef.current = notice;
    setReceiptNotice(notice);
    if (notice) {
      // Expiry is bounded even with no further daemon events.
      receiptTimer.current = window.setTimeout(() => {
        if (receiptNoticeRef.current === notice) {
          receiptNoticeRef.current = null;
          setReceiptNotice(null);
        }
      }, notice.ttlMs);
    }
  }, []);
  const [taskError, setTaskError] = useState<string | null>(null);
  const [inferenceProgress, setInferenceProgress] = useState<InferenceProgress | null>(null);
  const [inferenceTiming, setInferenceTiming] = useState<InferenceTiming | null>(null);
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

  const finishAsk = useCallback((accepted: boolean, error?: string) => {
    const pending = pendingAsk.current;
    if (!pending) return;
    pendingAsk.current = null;
    window.clearTimeout(pending.timer);
    setAskPending(false);
    if (error) setTaskError(error);
    pending.resolve(accepted);
  }, []);
  const uncertainAsk = 'Vision could not confirm the submitted request. Check task activity before retrying.';

  const refreshSidePanels = useCallback(async () => {
    const ws = session.current;
    if (!ws) return;
    pendingPoll.current?.abort();
    const poll = new AbortController();
    pendingPoll.current = poll;
    const {signal} = poll;
    const current = () => !signal.aborted && session.current === ws;
    const voiceAtStart = voiceRevision.current;
    const integrityAtStart = integrityRevision.current;
    try {
      const [statusRes, remRes, audRes] = await Promise.all([
        fetch('/api/status', {signal}),
        fetch('/api/reminders?status=pending', {signal}),
        fetch('/api/audit?limit=15', {signal}),
      ]);
      if (statusRes.ok) {
        const s = await statusRes.json();
        if (!current()) return;
        setModelId('Vision Core Engine');
        setLlmOnline(Boolean(s.model.online));
        // A poll started before an acknowledgement cannot undo a mute or integrity alert.
        if (integrityAtStart === integrityRevision.current) setIntegrity(s.integrity);
        if (voiceAtStart === voiceRevision.current && s.voice) {
          playback.current = activePlayback(s.voice);
          setVoice(s.voice);
        }
        setStats(s.stats);
        setAuditValid(Boolean(s.audit_chain_valid));
      }
      if (remRes.ok) {
        const r = await remRes.json();
        if (!current()) return;
        setReminders(r.reminders || []);
      }
      if (audRes.ok) {
        const a = await audRes.json();
        if (!current()) return;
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
    let handshake: number | undefined;

    const connect = () => {
      if (closed) return;
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
      const ws = new WebSocket(`${proto}://${window.location.host}/ws`);
      wsRef.current = ws;

      const current = () => !closed && wsRef.current === ws;
      handshake = window.setTimeout(() => {
        if (current() && session.current !== ws) ws.close();
      }, 8000);

      ws.onmessage = (ev) => {
        if (!current() || ws.readyState !== WebSocket.OPEN) return;
        try {
          const msg = JSON.parse(ev.data);
          if (session.current !== ws && msg.type !== 'hello') return;
          switch (msg.type) {
            case 'hello': {
              if (session.current === ws || typeof msg.voice?.muted !== 'boolean'
                || typeof msg.integrity?.verified !== 'boolean' || typeof msg.integrity.enforced !== 'boolean') return;
              window.clearTimeout(handshake);
              // Only retain a notice across a verified handshake for the same
              // session. Unknown/missing identity never carries it forward.
              const owner = typeof msg.session_id === 'string' && msg.session_id ? msg.session_id : null;
              if (!owner || noticeSession.current !== owner) {
                updateReceiptNotice(null);
                setTaskError(null);
              }
              noticeSession.current = owner;
              askReceipts.current = msg.ask_receipts === true;
              receiptNotices.current = msg.receipt_notices === true;
              if (receiptNotices.current && owner) {
                updateReceiptNotice(parseReceiptNotice(msg.task_progress?.receipt_warning));
              }
              session.current = ws;
              setConnected(true);
              void refreshSidePanels();
              setModelId('Vision Core Engine');
              setIntegrity(msg.integrity);
              playback.current = activePlayback(msg.voice);
              setVoice(msg.voice);
              if (msg.hud_theme === 'jarvis-cyan' || msg.hud_theme === 'vision-crimson') {
                setTheme(msg.hud_theme);
              }
              if (msg.task_progress && typeof msg.task_progress === 'object') {
                const p = msg.task_progress;
                setAgentState(p.state || 'idle');
                inferenceAllowed.current = ['thinking', 'executing'].includes(p.state);
                setActiveTool(p.tool || null);
                setTaskOutcome(p.outcome || 'idle');
                setLiveSteps(Array.isArray(p.steps) ? p.steps : []);
                const measured = !['running','cancelled','failed','partial'].includes(p.outcome);
                setInferenceTiming(measured ? activeInferenceTiming(p.inference_timing) : null);
                setTokensPerSec(measured ? activeDecodeRate(p.tokens_per_sec) : 0);
                setMessages([
                  ...(p.request ? [{id:'restored-request',role:'user' as const,text:String(p.request),ts:Number(p.started_at||0)*1000}] : []),
                  ...(p.reply ? [{id:'restored-reply',role:'assistant' as const,text:String(p.reply),ts:Number(p.finished_at||0)*1000}] : []),
                ]);
              }
              if (Array.isArray(msg.pending_approvals)) {
                setApprovals(msg.pending_approvals);
              }
              break;
            }
            case 'state':
              inferenceAllowed.current = !cancelled.current && ['thinking', 'executing'].includes(msg.state);
              setInferenceProgress(null);
              setAgentState(msg.state as AgentState);
              setActiveTool(msg.tool || null);
              break;
            case 'telemetry':
              setStats(msg.stats);
              break;
            case 'voice_state':
              voiceRevision.current++;
              playback.current = activePlayback(msg);
              setVoice((prev) => ({
                ...prev,
                state: msg.state ?? prev.state,
                playback_id: activePlayback(msg),
                message: typeof msg.message === 'string' ? msg.message : null,
                muted: typeof msg.muted === 'boolean' ? msg.muted : prev.muted,
                audio_available: typeof msg.audio_available === 'boolean' ? msg.audio_available : msg.state === 'audio_unavailable' ? false : prev.audio_available,
              }));
              break;
            case 'ask_ack': {
              const pending = pendingAsk.current;
              if (!pending || pending.socket !== ws || pending.id !== msg.request_id
                  || typeof msg.accepted !== 'boolean') break;
              finishAsk(msg.accepted, msg.accepted ? undefined : safeDaemonError(msg.message));
              break;
            }
            case 'user_message':
              setTaskError(null);
              cancelled.current = false;
              inferenceAllowed.current = false;
              setInferenceProgress(null);
              setInferenceTiming(null);
              setTokensPerSec(0);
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
            case 'inference_progress': {
              if (!inferenceAllowed.current || cancelled.current
                || typeof msg.elapsed_ms !== 'number' || !Number.isFinite(msg.elapsed_ms) || msg.elapsed_ms < 0
                || !Number.isSafeInteger(msg.chunks_received) || msg.chunks_received < 0) break;
              // Only refresh when displayed seconds or phase change.
              const elapsedSeconds = Math.floor(msg.elapsed_ms / 1000);
              const receiving = msg.chunks_received > 0;
              setInferenceProgress(prev => prev?.elapsedSeconds === elapsedSeconds && prev.receiving === receiving
                ? prev : {elapsedSeconds, receiving});
              break;
            }
            case 'reply': {
              if (msg.outcome_unknown === true && noticeSession.current !== null
                  && msg.session_id === noticeSession.current) {
                const notice = receiptNotices.current ? parseReceiptNotice(msg.receipt_warning) : null;
                updateReceiptNotice(notice || {id:null,ttlMs:600_000});
              }
              inferenceAllowed.current = false;
              setInferenceProgress(null);
              setTaskOutcome(String(msg.task_status || 'answered'));
              const measured = !cancelled.current && !['cancelled','failed','partial'].includes(msg.task_status);
              const decodeRate = measured ? activeDecodeRate(msg.tokens_per_sec) : 0;
              setInferenceTiming(measured ? activeInferenceTiming(msg.inference_timing) : null);
              setTokensPerSec(decodeRate);
              setMessages((prev) => [...prev.slice(-99),
                {
                  id: `a-${Date.now()}-${Math.random()}`,
                  role: 'assistant',
                  text: msg.text,
                  tokensPerSec: decodeRate,
                  steps: (msg.steps || []) as ToolStep[],
                  ts: Date.now(),
                },
              ]);
              // Retain the completed steps until the next request.
              refreshSidePanels();
              break;
            }
            case 'receipt_warning_dismissed':
              if (msg.session_id === noticeSession.current && typeof msg.id === 'string'
                  && receiptNoticeRef.current?.id === msg.id) updateReceiptNotice(null);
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
              setInferenceTiming(null);
              setTokensPerSec(0);
              integrityRevision.current++;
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
            case 'error': {
              const message = safeDaemonError(msg.message);
              setTaskError(message);
              inferenceAllowed.current = false;
              setInferenceProgress(null);
              setInferenceTiming(null);
              setTokensPerSec(0);
              setMessages((prev) => [...prev.slice(-99),
                { id: `err-${Date.now()}`, role: 'system', text: message, ts: Date.now() },
              ]);
              break;
            }
          }
        } catch {
          // Ignore malformed event.
        }
      };

      ws.onclose = () => {
        if (!current()) return;
        window.clearTimeout(handshake);
        pendingPoll.current?.abort();
        if (pendingAsk.current?.socket === ws) finishAsk(false, uncertainAsk);
        askReceipts.current = false;
        session.current = null;
        wsRef.current = null;
        inferenceAllowed.current = false;
        cancelled.current = false;
        setInferenceProgress(null);
        setInferenceTiming(null);
        setTokensPerSec(0);
        setConnected(false);
        setIntegrity(null);
        setLlmOnline(false);
        setStats(null);
        // The daemon cancels approvals for the disconnected session.
        setApprovals([]);
        timer = window.setTimeout(connect, 2000);
      };
    };

    connect();
    const poll = window.setInterval(refreshSidePanels, 15000);
    return () => {
      closed = true;
      window.clearTimeout(timer);
      window.clearTimeout(handshake);
      pendingPoll.current?.abort();
      finishAsk(false);
      window.clearTimeout(receiptTimer.current);
      session.current = null;
      window.clearInterval(poll);
      wsRef.current?.close();
    };
  }, [refreshSidePanels, finishAsk, updateReceiptNotice]);

  const sendPrompt = useCallback((text: string, source: 'text' | 'voice' = 'text') => {
    const trimmed = text.trim();
    const ws = session.current;
    if (!trimmed || ws?.readyState !== WebSocket.OPEN || pendingAsk.current) return false;
    inferenceAllowed.current = false;
    setInferenceProgress(null);
    setInferenceTiming(null);
    setTokensPerSec(0);
    if (!askReceipts.current) {
      // Compatible with older daemons; previously shipped protocol had
      // only a socket write acknowledgement.
      try { ws.send(JSON.stringify({ type: 'ask', text: trimmed, source })); }
      catch { setTaskError(uncertainAsk); return false; }
      return true;
    }
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
    return new Promise<boolean>(resolve => {
      const timer = window.setTimeout(() => {
        if (pendingAsk.current?.id === id) finishAsk(false, uncertainAsk);
      }, 5000);
      pendingAsk.current = {id, socket: ws, timer, resolve};
      setAskPending(true);
      try { ws.send(JSON.stringify({ type: 'ask', text: trimmed, source, request_id: id })); }
      catch { finishAsk(false, uncertainAsk); }
    });
  }, [finishAsk]);

  const resolveApproval = useCallback((approvalId: string, approved: boolean) => {
    const ws = session.current;
    if (ws?.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type: 'approval', approval_id: approvalId, approved }));
    setApprovals((prev) => prev.filter((a) => a.approval_id !== approvalId));
  }, []);

  const cancelTask = useCallback(() => {
    cancelled.current = true;
    inferenceAllowed.current = false;
    setInferenceProgress(null);
    setInferenceTiming(null);
    setTokensPerSec(0);
    if (session.current?.readyState === WebSocket.OPEN) {
      session.current.send(JSON.stringify({ type: 'cancel' }));
    } else {
      fetch('/api/cancel', { method: 'POST' });
    }
  }, []);

  // Check the displayed reply against the latest frame, even before React re-renders.
  const stopSpeech = useCallback((id: string) => {
    const ws = session.current;
    if (!id || playback.current !== id || ws?.readyState !== WebSocket.OPEN) return;
    ws.send(JSON.stringify({ type: 'stop_speech', playback_id: id }));
  }, []);

  const toggleMute = useCallback(() => {
    if (session.current?.readyState === WebSocket.OPEN) {
      session.current.send(JSON.stringify({ type: 'voice_mute', muted: !voice.muted }));
    }
  }, [voice.muted]);

  return {
    connected,
    inferenceProgress,
    inferenceTiming,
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
    receiptWarning: receiptNotice !== null,
    taskError,
    askPending,
    dismissTaskError: () => setTaskError(null),
    dismissReceiptWarning: () => {
      // A click from a previous render must not dismiss a newly arrived
      // warning. A server notice clears only after its exact acknowledgement.
      if (!receiptNotice || receiptNoticeRef.current !== receiptNotice) return;
      const ws = session.current;
      if (receiptNotice.id && receiptNotices.current) {
        if (ws?.readyState === WebSocket.OPEN) {
          try { ws.send(JSON.stringify({type:'dismiss_receipt_warning',id:receiptNotice.id})); }
          catch { /* Keep the notice until confirmed or expired. */ }
        }
      } else {
        updateReceiptNotice(null);
      }
    },
    approvals,
    reminders,
    audit,
    auditValid,
    theme,
    setTheme,
    sendPrompt,
    resolveApproval,
    cancelTask,
    stopSpeech,
    toggleMute,
    refreshSidePanels,
  };
}
