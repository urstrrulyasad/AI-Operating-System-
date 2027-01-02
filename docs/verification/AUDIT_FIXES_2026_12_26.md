# Audit follow-up — 26 December 2026

Audit baseline: main commit 59f25d0. Preserve the sealed model, safety policy,
offline design, and AI/Normal desktop modes.

| Finding | Disposition |
|---|---|
| 1 CRLF checkout | Confirmed. Explicit LF attributes for POSIX sources and extensionless scripts; CI checks a second checkout with core.autocrlf=true and runs the four reported regressions. |
| 2 HUD window matcher | Debian wlrctl documents repeated same-key selectors as OR, not AND. Nevertheless use individual exact-ID discovery and focus/minimize, with a fallback regression test. Real Wayland focus still needs laptop testing. |
| 3 Developer contact | Remove hardcoded private contact data from the distributed UI and current source. Developer name remains in About only; optional local contact config below. Prior Git commits/releases are not rewritten. |
| 4 Stale voice cancellation result | On acknowledged cancellation detach the prior task, suppress old cancelled replies, retain the replacement-command window. |
| 5 Non-JSON voice API errors | Validate response shape/status and task IDs; avoid recovery backoff for transient malformed HTTP responses. Uncertain submissions are not retried automatically. |
| 6 Tool argument hints | Catalog is generated from the actual registry, including required keys, allowed values and bounds; provide exact examples and a consistent refusal response. Real GGUF accuracy must be remeasured. |
| 7 Preview recursion and teardown | Prefer a user-selected window; for monitor-only portals require a tiled HUD and display only the right half. Hold a normal completion for 10 seconds; pending consent survives fast completion. Cancellation, hidden view, mode switch and idle timeout stop sharing. Physical portal integration pending. |
| 8 Chroot benchmark | Mount read-only proc and sys during offline benchmark; fail clearly on unavailable CPU flags; record CPU and measured memory; cache the binary by ISA. |
| 9 Cross-session metadata | Scope agent events to the requesting WebSocket session; foreign snapshots are neutral. Native status endpoint/stream expose lifecycle only. Session IDs are not a new authentication boundary. |
| 10 8 GB memory | Existing max was a ceiling, not a measured allocation. Add a 3400 MiB soft limit and retain 4200 MiB emergency ceiling. Record peak model RSS. Actual 8 GB stress/headroom benchmark pending. |
| 11 Workspace read context | Extract a context-independent file-reading helper; no passing None to a tool handler. |
| 12 Status polling | Replace repeated process spawning with one long-lived local lifecycle-only stream, heartbeat/reconnect, and no request content. |
| 13 Startup attribution | Intentional: keep startup, welcome and shell branding free of developer attribution; retain developer credit in About. |

## Optional private contact

For a personal installation only, create
`~/.config/vision-desktop/developer-contact.json` (or use XDG_CONFIG_HOME).
Set permissions to 0600 and enter the desired values locally:

```json
{"contact": "your optional support number", "email": "support@example.invalid"}
```

The fields are optional; invalid/absent config leaves the developer credit
without contact details. Do not commit this personal file or include it in
a public ISO. Previous releases and Git history may still contain old
values; removing them requires a separately coordinated history/release
cleanup.

## Verification boundaries

Unit and integration tests, mock window matching, a Windows-style Git
checkout, and the HUD production build verify the code paths. The CI ISO
job must independently complete a real offline rootfs benchmark, ISO
assembly, and release publication. Test the new ISO on a real 8 GB laptop
in both live and installed modes: actual microphone detection during
inference, stop-and-replace while speaking, Wi-Fi, focus/minimize, portal
screen capture, sustained memory/CPU/battery and model throughput. No claim
of 30–100 tokens/sec or hardware-specific battery savings is made without
measurement.
