import React, { useEffect, useState } from 'react';
import { Eye, Settings, Wifi, WifiOff } from 'lucide-react';
import { useVisionWS } from './hooks/useVisionWS';
import { CoreOrb } from './components/CoreOrb';
import { CommandPalette } from './components/CommandPalette';
import { TelemetryRail } from './components/TelemetryRail';
import { TaskTimeline } from './components/TaskTimeline';
import { ApprovalModal } from './components/ApprovalModal';
import { TerminalDrawer } from './components/TerminalDrawer';
import { SystemStatusDrawer } from './components/SystemStatusDrawer';
import { JarvisOverlay } from './components/JarvisOverlay';

export const App: React.FC = () => {
  const vision = useVisionWS();
  const [termOpen, setTermOpen] = useState(false);
  const [statusOpen, setStatusOpen] = useState(false);
  // Default to ambient Jarvis Core UI (hides all raw response text).
  const [consoleMode, setConsoleMode] = useState(false);
  const [reducedMotion, setReducedMotion] = useState(
    () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true,
  );
  const [a11yMode, setA11yMode] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && consoleMode && !termOpen && !statusOpen) {
        setConsoleMode(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [consoleMode, termOpen, statusOpen]);

  return (
    <div
      data-theme={vision.theme}
      data-reduced-motion={reducedMotion ? 'true' : 'false'}
      data-a11y={a11yMode ? 'true' : 'false'}
      className="h-screen w-screen flex flex-col hud-grid-bg overflow-hidden"
    >
      {/* Top Bar */}
      <header className="h-11 px-5 flex items-center justify-between border-b border-white/10 bg-black/35 backdrop-blur-md">
        <div className="flex items-center gap-3">
          <div className="w-2.5 h-2.5 rounded-full" style={{ background: 'var(--vision-accent)', boxShadow: 'var(--vision-glow)' }} />
          <span className="font-mono text-sm tracking-[0.28em] font-semibold">VISION OS</span>
          <span className="text-[10px] font-mono text-slate-400 border border-white/10 rounded px-1.5 py-0.5">
            v0.1 · BUILT BY ANSAR SHAIKH
          </span>
        </div>

        <div className="flex items-center gap-3 text-xs font-mono">
          {consoleMode && (
            <button
              onClick={() => setConsoleMode(false)}
              className="px-2.5 py-1 rounded-lg border border-white/10 hover:bg-white/10 transition flex items-center gap-1.5 text-slate-200"
              title="Switch to ambient Jarvis Core UI"
            >
              <Eye className="w-3.5 h-3.5 text-rose-400" />
              Jarvis Mode
            </button>
          )}
          <span className={`flex items-center gap-1.5 ${vision.connected ? 'text-emerald-400' : 'text-red-400'}`}>
            {vision.connected ? <Wifi className="w-3.5 h-3.5" /> : <WifiOff className="w-3.5 h-3.5" />}
            {vision.connected ? 'LINKED' : 'OFFLINE'}
          </span>
          <button
            onClick={() => setStatusOpen(true)}
            className="p-1.5 rounded-lg border border-white/10 hover:bg-white/10 transition"
            title="System & Integrity"
          >
            <Settings className="w-4 h-4" />
          </button>
        </div>
      </header>

      {!consoleMode ? (
        <JarvisOverlay
          state={vision.agentState}
          voice={vision.voice}
          activeTool={vision.activeTool}
          messages={vision.messages}
          integrity={vision.integrity}
          reducedMotion={reducedMotion}
          a11yMode={a11yMode}
          onToggleMute={vision.toggleMute}
          onToggleReducedMotion={() => setReducedMotion((v) => !v)}
          onToggleA11y={() => setA11yMode((v) => !v)}
          onOpenConsole={() => setConsoleMode(true)}
          onOpenSettings={() => setStatusOpen(true)}
          onOpenTerminal={() => setTermOpen(true)}
          onCancel={vision.cancelTask}
        />
      ) : (
        <main className="flex-1 min-h-0 flex gap-3 p-3">
          <TelemetryRail
            stats={vision.stats}
            modelId={vision.modelId}
            llmOnline={vision.llmOnline}
            tokensPerSec={vision.tokensPerSec}
            integrity={vision.integrity}
            voice={vision.voice}
            onQuickAction={(prompt) => vision.sendPrompt(prompt, 'text')}
            onToggleTerminal={() => setTermOpen((v) => !v)}
          />

          <section className="flex-1 min-w-0 flex flex-col gap-2">
            <CoreOrb state={vision.agentState} activeTool={vision.activeTool} />
            <CommandPalette
              messages={vision.messages}
              liveSteps={vision.liveSteps}
              agentState={vision.agentState}
              voice={vision.voice}
              integrityLocked={vision.integrity !== null && !vision.integrity.verified}
              onSend={(t) => vision.sendPrompt(t, 'text')}
              onCancel={vision.cancelTask}
              onToggleMute={vision.toggleMute}
            />
          </section>

          <TaskTimeline reminders={vision.reminders} audit={vision.audit} auditValid={vision.auditValid} />
        </main>
      )}

      <ApprovalModal approval={vision.approvals[0] || null} onResolve={vision.resolveApproval} />
      <TerminalDrawer open={termOpen} onClose={() => setTermOpen(false)} />
      <SystemStatusDrawer
        open={statusOpen}
        theme={vision.theme}
        reducedMotion={reducedMotion}
        a11yMode={a11yMode}
        integrity={vision.integrity}
        onThemeChange={vision.setTheme}
        onToggleReducedMotion={() => setReducedMotion((v) => !v)}
        onToggleA11y={() => setA11yMode((v) => !v)}
        onClose={() => setStatusOpen(false)}
      />
    </div>
  );
};
export default App;
