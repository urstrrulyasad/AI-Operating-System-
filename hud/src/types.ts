export type AgentState =
  | 'idle'
  | 'listening'
  | 'thinking'
  | 'executing'
  | 'awaiting_approval'
  | 'speaking'
  | 'error';

export type HudTheme = 'vision-crimson' | 'jarvis-cyan';

export interface IntegrityFailure {
  path: string;
  expected: string;
  actual: string | null;
  reason: string;
}

export interface IntegrityReport {
  verified: boolean;
  enforced: boolean;
  manifest_path: string;
  manifest_hash: string;
  checked_count: number;
  model_sha256_short: string;
  mode: string;
  failures: IntegrityFailure[];
}

export interface SystemStats {
  hostname: string;
  os: string;
  cpu_percent: number;
  cpu_cores_logical: number;
  cpu_cores_physical: number;
  ram_used_gb: number;
  ram_total_gb: number;
  ram_percent: number;
  disk_used_gb: number;
  disk_total_gb: number;
  disk_percent: number;
  uptime_minutes: number;
  battery?: { percent: number; plugged: boolean } | null;
}

export interface ToolStep {
  step: number;
  tool: string;
  arguments: Record<string, unknown>;
  thought?: string;
  tier: 'safe' | 'confirm' | 'blocked';
  status: string;
  reason?: string;
  result?: Record<string, unknown>;
}

export interface ChatEntry {
  id: string;
  role: 'user' | 'assistant' | 'system';
  text: string;
  source?: string;
  tokensPerSec?: number;
  steps?: ToolStep[];
  ts: number;
}

export interface PendingApproval {
  approval_id: string;
  tool_name: string;
  arguments: Record<string, unknown>;
  preview: string;
  reason: string;
  created_at: number;
  expires_at: number;
  status: string;
}

export interface ReminderItem {
  id: number;
  title: string;
  due_at: number;
  status: string;
}

export interface AuditEntry {
  id: number;
  ts: number;
  event_type: string;
  tool_name: string | null;
  risk_tier: string | null;
  decision: string | null;
  entry_hash: string;
}

export function activePlayback(voice: Pick<VoiceStatus, 'state' | 'playback_id'>) {
  const id = voice.playback_id;
  return voice.state === 'speaking' && typeof id === 'string' && /^[a-f0-9]{32}$/.test(id) ? id : null;
}

export interface VoiceStatus {
  playback_id?: string | null;
  enabled: boolean;
  state: string;
  wake_word: string;
  message?: string | null;
  audio_available: boolean;
  muted: boolean;
}

/** Rounded, non-content inference activity, not an estimate of completion. */
export interface InferenceProgress {
  elapsedSeconds: number;
  receiving: boolean;
}

/** Last validated stream for the current task, not task duration or decode rate. */
export interface InferenceTiming {
  first_content_ms: number;
  stream_ms: number;
}

export function activeInferenceTiming(value: unknown): InferenceTiming | null {
  if (!value || typeof value !== 'object') return null;
  const t = value as Partial<InferenceTiming>;
  const first = t.first_content_ms, total = t.stream_ms;
  if (typeof first !== 'number' || typeof total !== 'number'
    || !Number.isFinite(first) || !Number.isFinite(total)
    || first < 0 || first > total || total > 100000) return null;
  return {first_content_ms: first, stream_ms: total};
}

export function activeDecodeRate(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 && value < 100000 ? value : 0;
}
