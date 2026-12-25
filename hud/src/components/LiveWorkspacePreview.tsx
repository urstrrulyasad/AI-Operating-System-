import React, {useCallback, useEffect, useRef, useState} from 'react';
import {Monitor, MonitorUp, Square, ShieldCheck} from 'lucide-react';

interface Props {
  busy: boolean;
  activeTool: string | null;
  onOpenDesktop: () => void;
  visible: boolean;
}

export function LiveWorkspacePreview({busy, activeTool, onOpenDesktop, visible}: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const request = useRef(0);
  const [sharing, setSharing] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [error, setError] = useState('');
  const supported = typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getDisplayMedia;
  const stop = useCallback(() => {
    request.current++;
    stream.current?.getTracks().forEach(track => track.stop());
    stream.current = null;
    if (video.current) video.current.srcObject = null;
    setSharing(false);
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
  // A completed or cancelled job stops existing capture. Allow a user to
  // select a surface immediately before a task, but don't capture idle forever.
  const wasBusy = useRef(busy);
  useEffect(() => {
    if (wasBusy.current && !busy) stop();
    wasBusy.current = busy;
    if (!busy && sharing) {
      const timer = window.setTimeout(stop, 60000);
      return () => window.clearTimeout(timer);
    }
  }, [busy, sharing, stop]);

  async function start() {
    if (!supported || selecting || sharing) return;
    setError('');
    setSelecting(true);
    const id = ++request.current;
    try {
      // The OS/browser must display its user-consent picker. Low-fps, video only.
      const media = await navigator.mediaDevices.getDisplayMedia({
        video: {frameRate: {ideal: 2, max: 3}, width: {ideal: 960}, height: {ideal: 540}},
        audio: false,
      });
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
    <div className="preview-heading"><span><Monitor size={15}/> LIVE WORKSPACE</span><span className={sharing?'preview-live':'preview-off'}>{sharing?'LIVE':'NOT SHARING'}</span></div>
    <div className="workspace-video">
      <video ref={video} autoPlay playsInline muted aria-label="Locally shared screen or window" className={sharing?'visible':'hidden'}/>
      {!sharing&&<div className="preview-placeholder"><MonitorUp size={32}/><strong>{busy?'Task running in the desktop':'Actual desktop preview'}</strong><small>{activeTool?activeTool.replace(/_/g,' '):'Select a screen or window to monitor visual activity.'}</small></div>}
    </div>
    {sharing ? <button className="preview-action" onClick={stop}><Square size={13}/> Stop preview</button>
      : <button className="preview-action" onClick={start} disabled={!supported||selecting}>{selecting?'Choose a surface…':'Select window / screen'}</button>}
    {!supported&&<p className="preview-notice">Screen sharing is unavailable here. Open the real desktop instead.</p>}
    {error&&<p role="status" className="preview-notice">{error}</p>}
    <button className="preview-desktop" onClick={onOpenDesktop}>Open actual desktop <span aria-hidden="true">↗</span></button>
    <div className="preview-privacy"><ShieldCheck size={14}/><span>Explicit consent · local only · no recording</span></div>
    <p className="preview-notice">If the desktop offers monitor sharing only, the preview shows that visible display. Tile Vision left (Super+Left) and the task window right (Super+Right), or switch to Desktop mode for hidden windows.</p>
  </section>;
}
