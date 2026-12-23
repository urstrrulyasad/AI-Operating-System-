# Ultron OS — Security Audit Report

## Findings Summary (Independent Code & Adversarial Audit)

| Severity | Found | Fixed in This Audit | Remaining (Open/Architectural) |
| :--- | :---: | :---: | :---: |
| Critical | 0 | 0 | 0 |
| High | **6** | **6** | 0 (see architectural limits in `THREAT_MODEL.md`) |
| Medium | **7** | **6** | 1 (no signed manifest/dm-verity yet — tracked in `KNOWN_ISSUES.md`) |
| Low | **4** | **4** | 0 |

## Detailed Findings & Remediation

### High Severity (All Remediated)
1. **SEC-H01 — Symlink bypass on mutating file tools (`safety.py`, `files.py`):**
   - *Before:* `SafetyGate.classify()` normalized paths lexically without resolving symlinks, allowing `~/link -> /usr/share/ultron/policy.toml` to evade the immutable-path hard block.
   - *Fix:* Added `_candidate_paths()` resolving `os.path.realpath()` inside `SafetyGate.classify()`, plus `is_symlink()` refusal inside `file_write`, `file_copy`, `file_move`, and `file_delete`.
2. **SEC-H02 — Incomplete sealed manifest & missing anti-tamper checks (`integrity.py`, `build-iso.sh`, `repack-model.sh`):**
   - *Before:* `manifest.sha256` omitted `hud/**` and did not reject duplicate entries, invalid hex digests, absolute paths, symlinks, POSIX hard links, Unicode NFC collisions, or unexpected extra files.
   - *Fix:* Enforced all checks in `verify_manifest()`, opened files with `O_NOFOLLOW` on POSIX, and updated `build-iso.sh`/`repack-model.sh` to hash **all** files in `/usr/share/ultron/` and run `ultron-verify` inside the build chroot.
3. **SEC-H03 — Missing approval session binding, expiration race, arg hash, and voice prohibition (`safety.py`, `main.py`, `agent.py`):**
   - *Before:* Any caller could resolve any pending `approval_id`; no argument digest prevented post-approval substitution; `resolve_approval()` did not enforce `expires_at`; no `executed` flag enforced at-most-once execution.
   - *Fix:* Bound approvals to `(session_id, tool_name, canonical_args_sha256)`, rejected `source="voice"` approvals (`403`), enforced `expires_at` and replay set, added `consume_for_execution()`, and cancelled pending approvals on WebSocket disconnect.
4. **SEC-H04 — Missing strict tool-argument schema validation & loop guard (`agent.py`):**
   - *Before:* Tool arguments were only checked with `isinstance(..., dict)`, bypassing JSON Schema type/bounds checks.
   - *Fix:* Validated every tool call against `Draft202012Validator` (`spec.parameters`) and rejected extra unknown keys, plus added repeated-call loop detection and `<untrusted_tool_output>` prompt-injection delimiters with ANSI stripping.
5. **SEC-H05 — API/WebSocket/PTY exposure & sibling-prefix static traversal (`main.py`, `pty_bridge.py`):**
   - *Before:* `str(target).startswith(str(dist.resolve()))` allowed sibling-prefix escapes; no WebSocket `Origin` check; FastAPI `/docs` exposed; no `423` on approval/PTY endpoints; no body-size/rate limits or security headers.
   - *Fix:* Switched to `target.is_relative_to(dist_resolved)`, blocked `/docs`, `/redoc`, `/openapi.json` (returning `404`) in sealed mode, added localhost host check, WebSocket `Origin` check, constant-time `ULTRON_API_TOKEN` support, `413` (1 MiB), `429` (60 req/min), CSP/XFO/nosniff/referrer headers, and `423`/`1008` integrity locks across execution paths.
6. **SEC-H06 — Shell escalation & allowlist bypass vectors (`safety.py`, `tools/shell.py`):**
   - *Before:* Read-only prefix check lacked word boundaries (`ls_evil` could match `ls`), allowed `$VAR` expansion, omitted `sudo`/`pkexec`/`base64 -d`/`eval`/`python -c`/`find -delete`/`apt install`, and killed only direct PID on timeout.
   - *Fix:* Enforced word-boundary match, blocked `$`/`%`/`..`/chaining from auto-safe tier, expanded blocked regexes, sanitized subprocess env, and added POSIX process-group kill (`os.killpg`).

### Medium & Low Findings (Fixed Except Architectural Enhancement)
- **SEC-M01 — Real SQLite file-descriptor leak on error/corruption (`memory.py`):** Fixed by converting `_connect()` to a `@contextmanager` with explicit `conn.close()` in `finally:` plus automatic corruption backup/re-init.
- **SEC-M02 — Unredacted secrets & unbounded SQLite growth (`memory.py`):** Added `redact_secrets()` (`password=`, `token=`, `api_key=`, `Bearer`, `sk-...`) and `MAX_CONVERSATION_ROWS = 2000`.
- **SEC-M03 — Duplicate reminders (`memory.py`):** Added 30-second title+timestamp deduplication guard.
- **SEC-M04 — Silent exception swallowing (`scheduler.py`, `main.py`):** Replaced bare `except: pass` with structured `logging`.
- **SEC-M05 — Weak systemd sandboxing (`iso/includes.chroot/etc/systemd/system/*.service`):** Added `TasksMax`, `CapabilityBoundingSet=`, `RestrictSUIDSGID=yes`, `RestrictAddressFamilies=`, `PrivateDevices=yes` (LLM), `ReadWritePaths=/var/lib/ultron` (daemon), `StartLimitIntervalSec=60`, `StartLimitBurst=5`.
- **SEC-M06 — Chromium kiosk proxy leak risk (`labwc/autostart`):** Added `--no-proxy-server`.
- **SEC-M07 (OPEN — Architectural):** Manifests are unsigned SHA-256 (not Ed25519-signed + `dm-verity` + Secure Boot). Documented honestly in `THREAT_MODEL.md` and `KNOWN_ISSUES.md`.
- **SEC-L01..L04:** Pinned `piper-tts==1.2.0`; added CPU AVX2 feature check in `run_llama_server.sh`; fixed `piper_proc` cleanup bug in `tts.py`; disabled HUD Send button when integrity fails.

## Static Dangerous-Call & Secret Scan
- `eval(`, `exec(`, `pickle.`, `dangerouslySetInnerHTML`, `innerHTML`, `shell=True`, `__import__`, `importlib.import_module`: **0 matches**
- Hardcoded secrets (`AKIA...`, `sk-...`, `PRIVATE KEY`): **0 matches**
- External URLs in `hud/` or runtime Python: **0 matches** (strictly `127.0.0.1` / `localhost`)
- Expected `create_subprocess_shell` present in `daemon/ultron_daemon/tools/shell.py` (gated by `SafetyGate`, minimal env, process-group kill).
