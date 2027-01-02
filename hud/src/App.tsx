import React, { useState } from 'react';
import { useVisionWS } from './hooks/useVisionWS';
import { ApprovalModal } from './components/ApprovalModal';
import { TerminalDrawer } from './components/TerminalDrawer';
import { SystemStatusDrawer } from './components/SystemStatusDrawer';
import { JarvisStatusHome } from './components/JarvisStatusHome';

export const App: React.FC = () => {
  const vision = useVisionWS();
  const [termOpen, setTermOpen] = useState(false);
  const [statusOpen, setStatusOpen] = useState(false);
  const [compact, setCompact] = useState(() => {
    if (typeof window === 'undefined') return true;
    return new URLSearchParams(window.location.search).has('compact');
  });
  const [reducedMotion, setReducedMotion] = useState(
    () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true,
  );
  const [a11yMode, setA11yMode] = useState(false);
  const [modeError, setModeError] = useState('');
  const [switchingMode, setSwitchingMode] = useState(false);
  async function openDesktop() {
    if (switchingMode) return;
    setSwitchingMode(true);
    setModeError('');
    try {
      const res = await fetch('/api/desktop/normal-mode', {method:'POST'});
      if (!res.ok) throw new Error('Desktop switch unavailable');
    } catch {
      setModeError('Use Desktop in the native bar, or Super+N, to switch modes.');
    } finally {
      setSwitchingMode(false);
    }
  }

  return (
    <div
      data-theme={vision.theme}
      data-reduced-motion={reducedMotion ? 'true' : 'false'}
      data-a11y={a11yMode ? 'true' : 'false'}
      className="h-screen w-screen overflow-hidden"
    >
      <JarvisStatusHome
        onOpenDesktop={openDesktop}
        modeSwitching={switchingMode}
        modeError={modeError}
        taskOutcome={vision.taskOutcome}
        receiptWarning={vision.receiptWarning}
        taskError={vision.taskError}
        askPending={vision.askPending}
        onDismissTaskError={vision.dismissTaskError}
        onDismissReceiptWarning={vision.dismissReceiptWarning}
        inferenceProgress={vision.inferenceProgress}
        inferenceTiming={vision.inferenceTiming}
        messages={vision.messages}
        tokensPerSec={vision.tokensPerSec}
        llmOnline={vision.llmOnline}
        onSend={vision.sendPrompt}
        connected={vision.connected}
        state={vision.agentState}
        voice={vision.voice}
        activeTool={vision.activeTool}
        liveSteps={vision.liveSteps}
        audit={vision.audit}
        stats={vision.stats}
        integrity={vision.integrity}
        compact={compact}
        onToggleCompact={() => setCompact((v) => !v)}
        onToggleMute={vision.toggleMute}
        onOpenTerminal={() => setTermOpen(true)}
        onOpenSettings={() => setStatusOpen(true)}
        onCancel={vision.cancelTask}
        onStopSpeech={vision.stopSpeech}
      />

      <ApprovalModal approval={vision.approvals[0] || null} onResolve={vision.resolveApproval} onCancel={vision.cancelTask} />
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
