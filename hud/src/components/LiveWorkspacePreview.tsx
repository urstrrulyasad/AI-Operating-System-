import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Monitor, MonitorUp, Square, ShieldCheck} from 'lucide-react';

interface Props {
  busy: boolean;
  outcome?: string;
  activeTool: string | null;
  onOpenDesktop: () => void;
  visible: boolean;
}

export function LiveWorkspacePreview({busy, outcome, activeTool, onOpenDesktop, visible}: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const request = useRef(0);
  const [sharing, setSharing] = useState(false);
  const [cropMonitor, setCropMonitor] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [error, setError] = useState('');
  const supported = typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getDisplayMedia;
  const stop = useCallback(() => {
    request.current++;
    stream.current?.getTracks().forEach(track => track.stop());
    stream.current = null;
    if (video.current) video.current.srcObject = null;
    setSharing(false);
    setCropMonitor(false);
    setSelecting(false);
  }, []);

  useEffect(() => {
    function hide() {if (document.hidden) stop();}
    document.addEventListener('visibilitychange', hide);
    window.addEventListener('pagehide', stop);
    return () => {
      document.removeEventListener('visibilitychange', hide);
      window.removeEventListener('pagehide', stop);
      stop();
    };
  }, [stop]);
  useEffect(() => {if (!visible) stop();}, [visible, stop]);
  // Let the user see a completed fast task. A pending consent picker is
  // never invalidated just because the current task finished while selecting.
  const wasBusy = useRef(busy);
  const completedRecently = useRef(false);
  useEffect(() => {
    if (busy) completedRecently.current = false;
    if (wasBusy.current && !busy) {
      if (outcome === 'cancelled') stop();
      else completedRecently.current = true;
    }
    wasBusy.current = busy;
    if (!busy && sharing) {
      const timer = window.setTimeout(stop, completedRecently.current ? 10000 : 60000);
      return () => window.clearTimeout(timer);
    }
  }, [busy, outcome, sharing, stop]);

  function tiledLeft() {
    // Wayland may not expose absolute window position, so use the width and
    // require the user to tile Vision left explicitly before selecting a monitor.
    return window.outerWidth <= window.screen.availWidth * 0.60;
  }

  useEffect(() => {
    if (!sharing || !cropMonitor) return;
    // Only render the right half of a user-selected monitor. Never display
    // the entire monitor that contains this HUD. Stop if Vision is maximized.
    const paint = () => {
      if (!tiledLeft()) {
        stop();
        setError('Monitor preview stopped. Tile Vision on the left and the task window on the right.');
        return;
      }
      const v = video.current, c = canvas.current;
      if (!v || !c || !v.videoWidth || !v.videoHeight) return;
      const sourceWidth = Math.floor(v.videoWidth / 2);
      const targetWidth = Math.min(480, sourceWidth);
      const targetHeight = Math.min(720, Math.round(v.videoHeight * targetWidth / sourceWidth));
      if (c.width !== targetWidth) c.width = targetWidth;
      if (c.height !== targetHeight) c.height = targetHeight;
      c.getContext('2d')?.drawImage(v, v.videoWidth - sourceWidth, 0, sourceWidth, v.videoHeight, 0, 0, targetWidth, targetHeight);
    };
    paint();
    const timer = window.setInterval(paint, 500);
    return () => window.clearInterval(timer);
  }, [sharing, cropMonitor, stop]);

  async function start() {
    if (!supported || selecting || sharing) return;
    setError('');
    completedRecently.current = false;
    setSelecting(true);
    const id = ++request.current;
    try {
      // The OS/browser must display its user-consent picker. Low-fps, video only.
      const options: DisplayMediaStreamOptions & {selfBrowserSurface?: 'exclude'} = {
        video: {displaySurface: 'window', frameRate: {ideal: 2, max: 3}, width: {ideal: 960}, height: {ideal: 540}},
        audio: false,
        selfBrowserSurface: 'exclude',
      };
      const media = await navigator.mediaDevices.getDisplayMedia(options);
      if (request.current !== id || document.hidden || !visible) {
        media.getTracks().forEach(track => track.stop());
        return;
      }
      stream.current = media;
      const track = media.getVideoTracks()[0];
      if (!track || !video.current) {
        media.getTracks().forEach(t => t.stop());
        stream.current = null;
        throw new Error('No video track');
      }
      const surface = track.getSettings().displaySurface;
      const monitor = surface !== 'window' && surface !== 'browser';
      if (monitor && !tiledLeft()) {
        stop();
        setError('Monitor-only sharing: tile Vision left (Super+Left), task window right (Super+Right), then select the monitor again.');
        return;
      }
      setCropMonitor(monitor);
      track.addEventListener('ended', stop, {once: true});
      video.current.srcObject = media;
      setSharing(true);
      await video.current.play().catch(() => {});
    } catch {
      if (request.current === id) {
        setError('No preview selected. Try again or view the actual desktop.');
      }
    } finally {
      if (request.current === id) setSelecting(false);
    }
  }

  return <section className="workspace-preview">
    <div className="preview-heading"><span><Monitor size={15}/> LIVE WORKSPACE</span><span className={sharing?'preview-live':'preview-off'}>{sharing?(cropMonitor?'LIVE · RIGHT HALF':'LIVE'):'NOT SHARING'}</span></div>
    <div className="workspace-video">
      <video ref={video} autoPlay playsInline muted aria-label="Locally shared screen or window" className={sharing&&!cropMonitor?'visible':'preview-source-hidden'}/>
      {cropMonitor&&sharing&&<canvas ref={canvas} className="monitor-crop" aria-label="Live cropped right half of selected monitor"/>}
      {!sharing&&<div className="preview-placeholder"><MonitorUp size={32}/><strong>{busy?'Task running in the desktop':'Actual desktop preview'}</strong><small>{activeTool?activeTool.replace(/_/g,' '):'Select a screen or window to monitor visual activity.'}</small></div>}
    </div>
    {sharing ? <button className="preview-action" onClick={stop}><Square size={13}/> Stop preview</button>
      : <button className="preview-action" onClick={start} disabled={!supported||selecting}>{selecting?'Choose a surface…':'Select window / screen'}</button>}
    {!supported&&<p className="preview-notice">Screen sharing is unavailable here. Open the real desktop instead.</p>}
    {error&&<p role="status" className="preview-notice">{error}</p>}
    <button className="preview-desktop" onClick={onOpenDesktop}>Open actual desktop <span aria-hidden="true">↗</span></button>
    <div className="preview-privacy"><ShieldCheck size={14}/><span>Explicit consent · local only · no recording</span></div>
    <p className="preview-notice">Window sharing is preferred. For monitor-only sharing, tile Vision left (Super+Left) and the task window right (Super+Right); preview shows only the right half. Hidden windows require Desktop mode.</p>
  </section>;
}
