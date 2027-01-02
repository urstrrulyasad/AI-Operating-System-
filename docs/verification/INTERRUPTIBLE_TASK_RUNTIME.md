# Vision OS interruption and desktop acceptance checklist

The voice service submits a task without waiting for LLM inference. A running
task accepts the explicit interruption phrases "Hey Vision, stop current task"
and "Hey Vision, stop current task and open calculator". Push-to-talk also works.
A normal second request does not cancel ongoing work. "Stop listening" and "go
to sleep" intentionally disable wake listening; they are not task cancellation.

The daemon serializes tool execution. Cancellation invalidates queued requests,
cancels pending approvals, interrupts the LLM client and terminates a shell
process group started by the current task. A replacement waits until the active
tool releases the execution lock. It does not undo side effects, terminate an
unrelated desktop application or guarantee immediate termination of an external
desktop action. An unconfirmed voice Stop also suppresses speech from the
old task while polling its actual result; it reports the missing confirmation
and does not automatically authorize replacement. A confirmed Stop retains the
normal replacement window. Voice playback accepts only a plain final reply
with a consistent terminal task outcome; malformed finished responses use fixed
guidance, cancelled outcomes remain silent, and a fresh push-to-talk press
while reading the previous result takes priority over starting its speech.
The voice loop uses a short 100 ms timeout for
local task-status reads (including quiet-scan probes); an unavailable snapshot
does not cancel or resubmit a task. Submission and cancellation deadlines are
unchanged. Voice playback still uses echo suppression.

The LLM service is capped at three logical CPU workers and 300% systemd CPU
quota, with reduced batching and lower scheduling priority; the memory limit
allows the existing local 3B preset more headroom. These settings are targets,
not a measured battery-life claim. The public CI preset selection is unchanged.

## Real laptop tests (live USB and installed OS)

1. Cold boot; check BIOS/UEFI boot screens and Settings > About & Security.
   Confirm the author is not printed on startup, the existing emblem is retained,
   and the developer details appear in About.
2. Say "Hey Vision" or "Vision" (when short wake is enabled); then ask to open
   calculator. Verify microphone diagnostics, transcript, the opened app and
   spoken response. Repeat with headset and internal mic.
3. Ask a multi-step task; while executing say "Hey Vision, stop current task and
   open calculator". Verify no new steps from the old task, no stale approval,
   correct replacement, and UI/task audit outcome. Repeat under pending approval.
4. Verify a Word FSD and a text PDF can be read. Use a small local test project
   with IntelliJ already installed. Ask to read the FSD, open the project and
   build it. Confirm the IDE's actual build/test result, not merely app launch.
   A build may require explicit approval, a usable project path, build tools and
   existing dependencies. Scanned PDFs require OCR; extraction is limited.
5. Compare idle CPU, active inference CPU, responsiveness and battery power
   against the previous ISO under matched brightness, Wi-Fi and workload.
   In a terminal: `systemctl status vision-llm`, `systemctl --user status vision-voice`,
   `systemd-cgtop` and `free -h`. Run at least 30 minutes of idle and repeated
   commands, on AC and battery. Check the journal for OOM/restarts.
6. Repeat offline in both modes; verify hardware mute, lock screen and denied
   approvals prevent commands; confirm no changes to sealed runtime files.

Do not treat synthetic wake testing, fake LLM responses or the configured CPU
limits as proof of real microphone accuracy or sustained performance.

## HUD request errors

The HUD explicitly displays known daemon admission and microphone errors,
rather than silently leaving the previous response visible as if the submission
succeeded. Unrecognized error messages receive generic guidance; no command
is replayed automatically. A new accepted turn or session clears the notice.
When the daemon advertises request receipts, a typed command remains in the HUD
until the originating socket receives its matching admission receipt. This
receipt is not task completion; rejected or unconfirmed commands retain the
draft without resubmission. Waiting for a receipt is bounded to five seconds.
Older daemons retain their previous submission behavior.
