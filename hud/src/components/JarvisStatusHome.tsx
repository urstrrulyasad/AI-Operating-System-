import React, { useState } from 'react';
import { Activity, ArrowUpRight, Battery, Check, ChevronRight, Cpu, Folder, Globe2, HardDrive, Maximize2, Mic, MicOff, Minimize2, Send, Settings, ShieldCheck, ShieldAlert, Square, Terminal, Wifi, WifiOff } from 'lucide-react';
import {LiveWorkspacePreview} from './LiveWorkspacePreview';
import { activePlayback } from '../types';
import type { AgentState, AuditEntry, ChatEntry, InferenceProgress, InferenceTiming, IntegrityReport, SystemStats, ToolStep, VoiceStatus } from '../types';

interface Props {
  connected: boolean; state: AgentState; voice: VoiceStatus; activeTool: string | null;
  liveSteps: ToolStep[]; audit: AuditEntry[]; stats: SystemStats | null; integrity: IntegrityReport | null;
  inferenceProgress?: InferenceProgress | null;
  inferenceTiming?: InferenceTiming | null;
  receiptWarning?: boolean; onDismissReceiptWarning?: () => void;
  taskError?: string | null; onDismissTaskError?: () => void; askPending?: boolean;
  messages: ChatEntry[]; tokensPerSec: number; llmOnline: boolean; compact: boolean;
  onOpenDesktop: () => void; modeSwitching?: boolean; modeError?: string; taskOutcome?: string;
  onToggleCompact: () => void; onToggleMute: () => void; onOpenTerminal: () => void;
  onStopSpeech: (id: string) => void;
  onOpenSettings: () => void; onCancel: () => void; onSend: (text: string) => boolean | void | Promise<boolean>;
}

const readable = (s: string) => s.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
const states: Record<string, string> = {
  idle: 'Standby', listening: 'Listening', wake_listening: 'Standing by', thinking: 'Analyzing',
  executing: 'Executing', awaiting_approval: 'Approval required', speaking: 'Responding',
  transcribing: 'Recognizing speech', mic_overloaded: 'Check microphone', error: 'Attention required',
  muted: 'Microphone paused', disabled: 'Voice disabled',
};
const nonnegative = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0;
const percentage = (value: unknown): number | null =>
  nonnegative(value) && value <= 100 ? value : null;
const capacityDetail = (used: unknown, total: unknown, precision: number): string =>
  nonnegative(used) && nonnegative(total) && total > 0 && used <= total
    ? `${used.toFixed(precision)} / ${total.toFixed(precision)} GiB` : 'Not available';

function Gauge({ label, value, detail, icon: Icon }: {label: string; value: number | null; detail: string; icon: typeof Cpu}) {
  const measured = percentage(value);
  const n = measured ?? 0;
  return <div className="vision-gauge">
    <div className="gauge-ring" style={{background: `conic-gradient(var(--vision-accent) ${n * 3.6}deg, #183044 0deg)`}}>
      <div><Icon size={16}/><strong>{measured == null ? '—' : `${Math.round(n)}%`}</strong></div>
    </div>
    <div className="gauge-copy"><span>{label}</span><small>{detail}</small></div>
  </div>;
}
function Core({active}: {active: boolean}) {
  return <svg className="vision-core" viewBox="0 0 400 400" aria-hidden="true">
    <defs>
      <radialGradient id="vision-halo"><stop offset="0" stopColor="var(--vision-accent)" stopOpacity=".14"/><stop offset="1" stopColor="var(--vision-accent)" stopOpacity="0"/></radialGradient>
      <linearGradient id="vision-ring"><stop stopColor="var(--vision-accent)"/><stop offset=".5" stopColor="#dcffff"/><stop offset="1" stopColor="var(--vision-accent)"/></linearGradient>
    </defs>
    <circle cx="200" cy="200" r="190" fill="url(#vision-halo)"/>
    <g fill="none" stroke="var(--vision-accent)" opacity=".22">
      <circle cx="200" cy="200" r="184"/><circle cx="200" cy="200" r="158"/>
      <path d="M200 7V27M200 373V393M7 200H27M373 200H393"/>
      {Array.from({length:72},(_,i)=>{const a=i*Math.PI/36;return <line key={i} x1={200+Math.sin(a)*171} y1={200+Math.cos(a)*171} x2={200+Math.sin(a)*(i%6===0?181:176)} y2={200+Math.cos(a)*(i%6===0?181:176)} strokeWidth={i%6===0?2:1}/>})}
    </g>
    <g className={active ? 'vision-rotation' : ''} fill="none" strokeLinecap="square">
      <circle cx="200" cy="200" r="144" stroke="var(--vision-accent)" strokeWidth="5" strokeDasharray="112 30 42 45 142 24 74 435" transform="rotate(-84 200 200)" opacity=".9"/>
      <circle cx="200" cy="200" r="133" stroke="#83c2db" strokeWidth="1" strokeDasharray="2 9"/>
      <circle cx="200" cy="200" r="119" stroke="#a5d8e9" strokeWidth="2" strokeDasharray="57 19 22 26" opacity=".66"/>
    </g>
    <g fill="none" stroke="var(--vision-accent)">
      <circle cx="200" cy="200" r="101" strokeOpacity=".24" strokeWidth="12"/>
      <path d="M100 200A100 100 0 0 1 200 100 M200 300A100 100 0 0 1 300 200" strokeWidth="4" strokeLinecap="round"/>
      <path d="M200 119L270 159V241L200 281L130 241V159Z" strokeWidth="1" opacity=".48"/>
      <path d="M200 139L253 170V230L200 261L147 230V170Z" fill="#0a2135" stroke="url(#vision-ring)" strokeWidth="2"/>
      <path d="M170 175L200 230L230 175M182 175L200 209L218 175" stroke="url(#vision-ring)" strokeWidth="5" strokeLinejoin="round"/>
    </g>
    <circle cx="200" cy="200" r="191" fill="none" stroke="var(--vision-accent)" strokeWidth="1" opacity=".3" strokeDasharray="2 14"/>
    <g stroke="#e2ad68" strokeWidth="2" opacity=".85"><path d="M48 110v-18h18M334 92h18v18M48 290v18h18M334 308h18v-18"/></g>
  </svg>;
}
export const JarvisStatusHome: React.FC<Props> = (p) => {
  const [command,setCommand] = useState('');
  const [sideTab,setSideTab] = useState<'workspace'|'system'>('workspace');
  const playback = p.connected ? activePlayback(p.voice) : null;
  const busy = ['thinking','executing','awaiting_approval','speaking'].includes(p.state);
  const active = p.connected && (busy || ['listening','transcribing','speaking'].includes(p.voice.state));
  const key = p.state === 'idle' ? p.voice.muted ? 'muted' : p.voice.state : p.state;
  const progress = p.connected && busy ? p.inferenceProgress : null;
  const unverified = p.taskOutcome === 'unverified' && !busy;
  const outcomeLabel = unverified ? 'Outcome unverified' : readable(p.taskOutcome || 'last request');
  const outcomeGuidance = unverified && !['listening','transcribing','speaking'].includes(p.voice.state);
  const label = !p.connected ? 'Core disconnected' : progress ? 'Generating response'
    : outcomeGuidance ? 'Outcome unverified' : states[key] || 'Standby';
  const verified = p.integrity?.verified === true;
  const locked = p.integrity?.enforced && p.integrity.verified === false;
  const ready = p.connected && !locked && p.voice.enabled && !p.voice.muted && p.voice.audio_available && !['idle','disabled','muted','mic_overloaded'].includes(p.voice.state);
  const lastAssistant = [...p.messages].reverse().find(m=>m.role==='assistant');
  const lastUser = [...p.messages].reverse().find(m=>m.role==='user');
  const activity = p.liveSteps.length ? p.liveSteps.slice(-6).map((s,i)=>({key:`s-${i}`,tool:s.tool,status:s.status})) :
    p.audit.filter(a=>a.event_type==='tool_call' && a.tool_name).slice(0,5).map(a=>({key:String(a.id),tool:a.tool_name!,status:a.decision||'unknown'}));
  const canSend = p.connected && !locked && !busy && !p.askPending;
  const micLabel = !p.connected ? 'Microphone status unknown' : p.voice.muted ? 'Unmute microphone' : 'Mute microphone';
  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!canSend || !command.trim()) return;
    const submitted = command;
    // Retain the text until the matching receipt says admission succeeded.
    // An asynchronous response must not erase a newer draft.
    void Promise.resolve(p.onSend(submitted.trim())).then(accepted => {
      if (accepted !== false) setCommand(current => current === submitted ? '' : current);
    });
  }
  return <main className={`vision-command-deck ${p.compact?'vision-compact':''}`}>
    <header className="deck-header">
      <div className="deck-brand"><div className="vision-mark">V</div><div><strong>VISION<span> OS</span></strong><small>LOCAL INTELLIGENCE</small></div></div>
      <div className="deck-link"><span className={p.connected?'live-dot':'offline-dot'}/>{p.connected?'CORE LINKED':'OFFLINE'}<span className="header-divider"/> {verified?<ShieldCheck size={16}/>:<ShieldAlert size={16}/>} {!p.connected?'UNKNOWN':verified?'SEALED':locked?'LOCKED':'VERIFYING'}</div>
      <nav className="deck-controls">
        <div className="mode-switch" aria-label="Desktop mode"><span aria-current="true">AI Mode</span><button disabled={p.modeSwitching} onClick={p.onOpenDesktop} title="Switch to manual desktop (Super+N)">Desktop</button></div>
        <button title={micLabel} aria-label={micLabel} disabled={!p.connected}
          aria-pressed={p.connected ? p.voice.muted : undefined} onClick={p.onToggleMute}>
          {!p.connected ? <WifiOff size={18}/> : p.voice.muted ? <MicOff size={18}/> : <Mic size={18}/>}
        </button>
        <button title="Terminal" aria-label="Terminal" onClick={p.onOpenTerminal}><Terminal size={18}/></button>
        <button title="Settings" aria-label="Settings" onClick={p.onOpenSettings}><Settings size={18}/></button>
        <button title={p.compact?'Expand interface':'Compact interface'} aria-label={p.compact?'Expand interface':'Compact interface'} onClick={p.onToggleCompact}>{p.compact?<Maximize2 size={18}/>:<Minimize2 size={18}/>}</button>
      </nav>
    </header>
    <div className="deck-grid">
      <aside className="deck-panel activity-panel">
        <div className="panel-heading"><Activity size={15}/> TASK ACTIVITY</div>
        <div className="mission"><small>CURRENT REQUEST</small><p>{busy?(lastUser?.text||readable(p.activeTool||'Working')):lastUser?.text||'Awaiting your command'}</p><span className={busy?'task-live':'task-idle'}>{busy?'IN PROGRESS':lastUser?outcomeLabel.toUpperCase():'STANDBY'}</span></div>
        <div className="progress-label"><h3>Execution log</h3><span>{p.liveSteps.length} recorded</span></div>
        {busy&&p.activeTool&&<div className="running-step"><Activity size={14}/><div>{readable(p.activeTool)}<small>Running now</small></div></div>}
        <div className="activity-list">{activity.length?activity.map(s=><div key={s.key} className="activity-row">{['ok','executed','executed_discovered'].includes(s.status)?<Check size={15}/>:<ChevronRight size={15}/>}<div>{readable(s.tool)}<small>{readable(s.status)}</small></div></div>):<p className="muted-copy">Tool activity will appear here as Vision works.</p>}</div>
        <div className="last-response"><h3>Last response</h3><p>{lastAssistant?.text||'No response yet.'}</p></div>
      </aside>
      <section className="deck-main">
        <div className="core-label"><span className={ready?'live-dot':'offline-dot'}/>{!p.connected?'MIC STATUS UNKNOWN':p.voice.muted?'MICROPHONE PAUSED':ready?'VOICE AVAILABLE':p.voice.state==='mic_overloaded'?'MIC INPUT OVERLOADED':'VOICE NOT READY'}</div>
        <Core active={active}/>
        <div className="core-status" role="status"><h1>{label}</h1><p>{!p.connected?'Reconnecting automatically. Use Super+N to switch to Desktop.':progress?progress.receiving?'Receiving model output':'Waiting for model output':p.activeTool?`${readable(p.activeTool)} in progress`:busy?'Processing your request':outcomeGuidance?'Check the active application for the result, or enter another command.':ready?'Say “Hey Vision” or enter a command.':'Enter a command or check voice settings.'}</p>{progress&&<p aria-hidden="true" data-testid="inference-elapsed">{progress.elapsedSeconds}s elapsed</p>}</div>
        {p.connected && p.receiptWarning && <div className="mode-error" role="alert">
          <p>A desktop action may have run. Check the desktop before retrying.</p>
          <button type="button" className="stop-task" onClick={p.onDismissReceiptWarning}>Dismiss notice</button>
        </div>}
        {p.connected && p.taskError && <div className="mode-error" role="alert">
          <p>{p.taskError}</p>
          <button type="button" className="stop-task" onClick={p.onDismissTaskError}>Dismiss error</button>
        </div>}
        {p.modeError&&<p role="alert" className="mode-error">{p.modeError}</p>}
        {(busy || playback) && <div className="flex gap-2">
          {busy && <button type="button" className="stop-task" onClick={p.onCancel}><Square size={13}/> Stop task</button>}
          {playback && <button key={playback} type="button" className="stop-task" onClick={() => p.onStopSpeech(playback)}>Stop speaking</button>}
        </div>}
        <form className="command-entry" onSubmit={submit}>
          <Mic size={18}/><input aria-label="Ask Vision" placeholder={!p.connected?'Waiting for Vision Core…':busy?'Task in progress…':p.askPending?'Confirming request…':'Ask Vision to do anything supported…'} value={command} onChange={e=>setCommand(e.target.value)} disabled={!canSend} maxLength={4000}/>
          <button title="Send command" aria-label="Send command" type="submit" disabled={!canSend||!command.trim()}><Send size={18}/></button>
        </form>
        <div className="quick-actions">
          <button disabled={!canSend} onClick={()=>p.onSend('open files')}><Folder size={16}/> Files</button>
          <button disabled={!canSend} onClick={()=>p.onSend('open browser')}><Globe2 size={16}/> Browser</button>
          <button onClick={p.onOpenTerminal}><Terminal size={16}/> Terminal</button>
          <button onClick={p.onOpenSettings}><Settings size={16}/> Settings</button>
        </div>
      </section>
      <aside className="deck-panel telemetry-panel">
        <div className="deck-side-tabs" role="group" aria-label="Right panel">
          <button aria-pressed={sideTab==='workspace'} onClick={()=>setSideTab('workspace')}>Workspace</button>
          <button aria-pressed={sideTab==='system'} onClick={()=>setSideTab('system')}>System</button>
        </div>
        <div hidden={sideTab!=='workspace'}><LiveWorkspacePreview busy={busy} outcome={p.taskOutcome} activeTool={p.activeTool} visible={sideTab==='workspace'&&!p.compact&&!p.modeSwitching} onOpenDesktop={p.onOpenDesktop}/></div>
        {sideTab==='system'&&<><div className="panel-heading"><Cpu size={15}/> SYSTEM TELEMETRY</div>
        <Gauge label="Processor" value={percentage(p.stats?.cpu_percent)} detail={Number.isSafeInteger(p.stats?.cpu_cores_logical)&&p.stats!.cpu_cores_logical>0?`${p.stats!.cpu_cores_logical} logical threads`:'Not available'} icon={Cpu}/>
        <Gauge label="Memory" value={percentage(p.stats?.ram_percent)} detail={capacityDetail(p.stats?.ram_used_gb,p.stats?.ram_total_gb,1)} icon={Activity}/>
        <Gauge label="Storage" value={percentage(p.stats?.disk_percent)} detail={capacityDetail(p.stats?.disk_used_gb,p.stats?.disk_total_gb,0)} icon={HardDrive}/>
        <div className="inference-card"><div className="panel-heading"><ArrowUpRight size={15}/> INFERENCE</div><strong>{p.tokensPerSec>0?p.tokensPerSec.toFixed(1):'—'} <small>tok/s</small></strong><span>{p.tokensPerSec>0?'Last measured generation':'No generation measured'}</span>{p.connected&&p.inferenceTiming&&<span data-testid="inference-timing">Last validated model stream: first content {p.inferenceTiming.first_content_ms.toFixed(0)} ms · total {p.inferenceTiming.stream_ms.toFixed(0)} ms</span>}<div className="mini-status"><span className={p.llmOnline?'live-dot':'offline-dot'}/>{p.llmOnline?'Local model online':'Model not ready'}</div></div>
        <div className="power-line"><Battery size={17}/><span>{percentage(p.stats?.battery?.percent)!==null&&typeof p.stats?.battery?.plugged==='boolean'?`${Math.round(p.stats.battery.percent)}% · ${p.stats.battery.plugged?'AC power':'Battery power'}`:'Power status unavailable'}</span></div>
      </>}
        {sideTab==='workspace'&&<div className="workspace-summary"><div className="panel-heading"><Activity size={14}/> LIVE TASK STATUS</div><strong>{busy?label:p.taskOutcome&&p.taskOutcome!=='idle'?outcomeLabel:'Standby'}</strong><small>{p.liveSteps.length} recorded steps · {p.tokensPerSec>0?p.tokensPerSec.toFixed(1)+' tok/s':'No generation measured'}</small><button className="preview-desktop" onClick={()=>setSideTab('system')}>View system telemetry ↗</button></div>}
      </aside>
    </div>
    <footer className="deck-footer"><span><ShieldCheck size={13}/> LOCAL PROCESSING <i/>{verified?' INTEGRITY VERIFIED':' INTEGRITY UNKNOWN'}</span><span>{p.connected?<Wifi size={13}/>:<WifiOff size={13}/>} {p.stats?.hostname||'Vision OS'}</span><span>VISION OS <b>·</b> DEBIAN CORE</span></footer>
  </main>;
};
