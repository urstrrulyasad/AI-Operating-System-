import React, { useEffect, useRef } from 'react';
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import { X } from 'lucide-react';

interface Props {
  open: boolean;
  onClose: () => void;
}

export const TerminalDrawer: React.FC<Props> = ({ open, onClose }) => {
  const hostRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open || !hostRef.current) return;
    const term = new Terminal({
      fontFamily: '"JetBrains Mono", monospace',
      fontSize: 12,
      cursorBlink: true,
      theme: { background: '#050608', foreground: '#e6edf3', cursor: '#ff2e43' },
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(hostRef.current);
    fit.fit();

    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(`${proto}://${window.location.host}/ws/terminal`);
    ws.onopen = () => {
      ws.send(JSON.stringify({ type: 'resize', rows: term.rows, cols: term.cols }));
    };
    ws.onmessage = (ev) => term.write(ev.data);
    term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) ws.send(data);
    });

    const onResize = () => {
      fit.fit();
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'resize', rows: term.rows, cols: term.cols }));
      }
    };
    window.addEventListener('resize', onResize);

    return () => {
      window.removeEventListener('resize', onResize);
      ws.close();
      term.dispose();
    };
  }, [open]);

  if (!open) return null;

  return (
    <div className="fixed bottom-0 left-0 right-0 z-40 h-64 hud-panel border-t border-[var(--vision-border)] flex flex-col">
      <div className="flex items-center justify-between px-4 py-1.5 border-b border-white/10 text-[11px] font-mono text-slate-300">
        <span>VISION PTY TERMINAL</span>
        <button onClick={onClose} className="hover:text-white">
          <X className="w-4 h-4" />
        </button>
      </div>
      <div ref={hostRef} className="flex-1 p-2 overflow-hidden" />
    </div>
  );
};
