# Vision OS dual desktop modes

Vision has one native Wayland desktop session. Its original, Vision-branded
desktop uses a translucent top status bar, floating dock, running-window
taskbar, search, workspaces, files, browser, terminal, Store, Wi-Fi and
settings. It is fully usable manually; it is not a mock desktop in a browser.

* **AI mode:** use Vision AI in the dock or `Super+V`. The command deck
  displays real agent state, recorded steps, the active tool, actual outcome,
  last response, stop control and system telemetry.
* **Normal/Desktop mode:** click Desktop in the bar/dock/HUD or `Super+N`.
  The dedicated HUD window is minimized; all real applications, background
  tasks, user session and enabled voice service remain running. Returning to
  AI mode restores that same window (or opens it if not running).
* The last chosen mode is stored in the current user's XDG configuration.
  A fresh live USB defaults to Normal; a fresh installed system defaults to
  AI. On subsequent starts, the user's choice is honored.
* The bar's AI status only shows lifecycle state, never request text or tool
  results. Reconnecting to the HUD receives a bounded in-memory task snapshot.
  No fabricated percentage is shown: multi-step tasks have unknown length.

## Real visual monitoring

AI mode's Workspace tab has a live preview. Click **Select window / screen**
and explicitly choose a surface in Chromium's OS picker. The selected live
video stays in the local HUD, no audio capture, storage, upload, recording or
LLM screenshot processing. Capture requests at most 3 frames/sec and stops
on task cancellation, mode switch, hidden page, system stop-share,
10 seconds after normal task completion, or after 60 seconds idle. A fast
completion does not invalidate an open consent picker. **Screen sharing is off by default.**

The xdg-desktop-portal backend depends on installed hardware/compositor.
Wayfire/wlr may expose entire monitors only, not individual windows. In that
case Vision cannot capture invisible/occluded windows automatically. Instead,
use real native windows directly: tile the HUD left with Super+Left and the
working app right with Super+Right, then select the monitor to preview only
its right half, or switch to Desktop mode to inspect the actual app. Vision
rejects monitor-wide preview while maximized; correct left/right placement is
the user’s responsibility because Wayland may hide absolute window position. No synthetic screenshot is substituted. Do not share sensitive
windows/monitors. Manual mode does not force the mic on; existing microphone
privacy settings remain independent.

## Physical acceptance (live USB and installation)

1. Boot each environment; select both modes with dock, HUD and shortcuts;
   verify preference survives reboot and other apps stay open.
2. While a long safe task runs, switch to Normal and return: steps and
   actual state must remain available, and the task must not restart.
3. With a terminal or text editor open, select it in the preview picker
   (or an available display). Observe real changing contents. Cancel the
   picker; test stop-share, task cancellation, mode change, loss of session
   and idle timeout. Confirm no screen recording file or network upload.
4. If only monitor sharing is offered, verify native split view; check the
   actual task window remains usable by keyboard/mouse. Check 1366x768 and
   larger displays, CPU, RAM and battery against the previous release.
5. Exercise GUI actions, wake-word, interruption, approval, Wi-Fi, search,
   manual file operations, browser and app launch in both modes.
6. On an existing installation using older user-specific Wayfire/Waybar
   configurations, compare the new /etc/skel defaults before migrating;
   do not blindly overwrite personalized user settings.

Automated tests cover the lifecycle mirror, same-origin mode endpoint,
active-session and argument checks, native switch commands using a simulated
wlrctl and uninterrupted concurrent execution. Physical window focus and
portal capture remain laptop acceptance tests, not simulated pass claims.
