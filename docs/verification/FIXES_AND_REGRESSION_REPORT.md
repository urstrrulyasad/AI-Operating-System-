# Ultron OS — Fixes & Regression Report

Every real defect discovered during independent verification was fixed cleanly inside existing architecture and locked down with automated regression tests (re-verified via `scripts/verify-all.ps1`).

| Fix ID | Defect Discovered | File(s) Modified | Verification / Retest |
| :--- | :--- | :--- | :--- |
| FIX-01 | `lstrip("./")` turned `../evil.gguf` into `evil.gguf` | `daemon/ultron_daemon/integrity.py` | **PASS** (`test_manifest_blocks_path_traversal`) |
| FIX-02 | Missing duplicate, invalid hex, absolute path, symlink, hardlink, Unicode collision & extra-file checks; missing `hud/**` in manifest | `integrity.py`, `iso/build-iso.sh`, `iso/repack-model.sh` | **PASS** (`test_integrity_detects_duplicates_invalid_hex_abs_extra_and_empty`) |
| FIX-03 | Symlink bypass in `SafetyGate` for mutating file tools | `safety.py`, `tools/files.py` | **PASS** (`os.path.realpath()` + `is_symlink()` refusal) |
| FIX-04 | Unbound approvals, no arg hash, expiration race, replay risk, no voice-approval prohibition | `safety.py`, `agent.py`, `main.py` | **PASS** (`test_approval_binding_replay_session_isolation_and_voice_block`) |
| FIX-05 | Missing `jsonschema` tool argument validation, loop guard & `<untrusted_tool_output>` isolation | `agent.py` | **PASS** (`test_agent_rejects_invalid_and_extra_tool_args_and_prevents_loops`, `test_untrusted_output_sanitization`) |
| FIX-06 | Static sibling-prefix traversal, exposed `/docs` fallback (returned 200 via SPA route!), missing Origin/token/413/429/CSP/423 | `main.py`, `pty_bridge.py` | **PASS** (`test_api_security_headers_docs_disabled_origin_token_and_423`) |
| FIX-07 | Shell allowlist boundary (`ls_evil`), `$VAR` expansion, missing escalation regexes, direct-PID-only kill | `safety.py`, `tools/shell.py` | **PASS** (`test_safety_blocks_escalation_obfuscation_and_unknown_tools`, `test_shell_boundary_prefix_and_env_expansion_not_auto_safe`) |
| FIX-08 | **Real SQLite file-descriptor leak** (`with sqlite3.connect` never closes connection!) causing `WinError 32` during corruption recovery | `memory.py` | **PASS** (`@contextmanager` + `conn.close()` in `finally:`; `test_memory_redaction_dedup_and_corruption_recovery`) |
| FIX-09 | Missing secret redaction, conversation retention limit, duplicate reminder guard, silent scheduler exception | `memory.py`, `scheduler.py` | **PASS** |
| FIX-10 | Unpinned `piper-tts`, missing AVX2 check, `piper_proc` cleanup bug in `tts.py`, missing `--no-proxy-server`, missing systemd hardening | `build-iso.sh`, `run_llama_server.sh`, `tts.py`, `autostart`, `*.service` | **PASS** (`bash -n` + voice pytest) |
| FIX-11 | HUD showed `INTEGRITY ALERT` while loading & left Send enabled when locked | `TelemetryRail.tsx`, `CommandPalette.tsx`, `App.tsx` | **PASS** (`npm run build`) |

## Final Regression Run Summary (`scripts/verify-all.ps1`)
- `generate_eval_500.py`: **520 validated cases**
- `daemon` pytest: **39 passed, 0 failed** (4.01s)
- `llm/tests` pytest: **4 passed, 0 failed** (2.06s)
- `voice` pytest: **6 passed, 0 failed** (0.55s)
- `hud` `tsc --noEmit && vite build`: **0 errors**
- `bash -n` + PowerShell parser + LF check: **0 errors**
