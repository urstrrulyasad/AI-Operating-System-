# General task runtime and desktop verification

Vision's task engine is general-purpose within its supported tool permissions. The
assistant can combine application launches, workspace search/read/list, new file
creation (requires approval), reminders, and OS controls. The desktop broker uses
the active user's account, bounded files, no symlink traversal, and no hidden or
sensitive paths. Arbitrary program execution and destructive modifications are
not silently authorized. A project workflow may require tools not yet registered.

The task limit is 16 steps (24 hard cap) and a 600-second cooperative deadline
between steps. Cancellation remains higher priority than model planning.
Long task context preserves the objective and recent verified tool results.
The last real inference rate is shown, not an estimate.

## Reproduce the desktop preview

From the repository root: `cd hud && npm ci && npm run dev`. Open
`http://127.0.0.1:5173/preview.html`. This uses the production command deck
component with clearly labeled sample activity and hardware data; it is not
a live OS installation. Production build includes only the real entry.
The installed launcher opens the full command deck; pass `--compact`
to request the small overlay.

## Performance acceptance on a real laptop

1. Boot live USB; then install and repeat. Check wake word, typed requests,
   stop/replace during a long command, file search/read and approval prompts,
   network scanner, sleep/resume, and sustained battery use.
2. With Vision idle, run `vision-benchmark --runs 3 --tokens 96`.
   Save the JSON output. Decode rate is from llama-server's actual timing,
   distinct from prompt evaluation and end-to-end latency. Warm-up is discarded.
   Optionally run `vision-benchmark --stream-timing --runs 3 --tokens 96`
   on an idle Linux system. This separate mode measures request start to first
   nonblank assistant content event and to the terminal completed SSE event
   using a monotonic clock. Output is timing-only (no prompts, text, reasoning,
   tool data or model identifier); the warm-up is discarded, and a token-cap
   finish is recorded as `length`. The loopback request has byte and wall-time
   bounds, and malformed or incomplete streams yield no report. This is
   model-transport latency, not time to an independently validated HUD reply or
   spoken response; tool steps, assistant validation, rendering and TTS are
   not included. Existing default decode-rate benchmark and CI are unchanged.
3. Repeat on AC and battery (restart the model service after changing power state
   to apply the automatically selected launch-time profile). Check idle CPU,
   interactive latency, sustained thermals, RAM, and 1h/8h/24h stability.
4. The 30–100 tok/s range is a performance goal, not a guarantee. Model size,
   memory bandwidth, CPU topology and power policy affect it; choosing a smaller
   sealed preset can trade reasoning quality for speed. Do not claim target met
   unless the benchmark reports it on the tested hardware.

The ISO workflow benchmarks the actual packaged model inside the built rootfs
with networking disabled, then publishes MODEL_BENCHMARK.json with the release.
This runner measurement is not a physical laptop benchmark. The existing
1.5B public release preset and locally selected model are not automatically swapped.

## Local HUD/daemon integration (synthetic only)

With the daemon's development dependencies installed and a local Chromium
binary available, run the opt-in browser regression from `hud/`:

```bash
VISION_TEST_PYTHON=/path/to/daemon/.venv/bin/python \
CHROMIUM_PATH=/path/to/chromium npm run test:daemon-integration
```

The test builds the real HUD and launches a new daemon using an ephemeral
loopback port and temporary database. Inference, telemetry and desktop actions
use fixtures; actual model generation, microphone, native apps and installation
are not exercised. It verifies Stop during waiting inference, reply restoration
after reconnect, invalidation of a disconnected approval, explicit HUD approval
with voice approval refused, and Stop inside the approval dialog. The dialog
starts with neutral focus (Enter does not act), and Tab/Shift+Tab stay within
its controls while it is open.
