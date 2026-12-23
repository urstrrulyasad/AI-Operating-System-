# Ultron OS — Threat Model & Sealed Architecture Limits

## Assets
1. Sealed LLM weights (`/usr/share/ultron/model/ultron-llm.gguf`).
2. Sealed voice models (`/usr/share/ultron/voice/*`).
3. Sealed policy, prompt, schemas, GBNF, HUD static assets (`/usr/share/ultron/*`).
4. User data, reminders, notes, and hash-chained audit log (`/var/lib/ultron/ultron.db`).
5. Host OS execution privileges (unprivileged `ultron` user; no root daemon).

## Threat Actors & Mitigations

| Threat Actor | Attack Vector | Current Mitigation | Residual Risk |
| :--- | :--- | :--- | :--- |
| Untrusted LLM output / prompt injection | Malformed tool calls, indirect injection from files/terminal/memory, loop DoS | GBNF/JSON schema + `Draft202012Validator` + `<untrusted_tool_output>` isolation + 3-tier `SafetyGate` + 5-step cap + repeated-call loop guard | Small 1.5B model may still *propose* bad actions; deterministic Python layer prevents execution |
| Standard unprivileged user (`ultron`) | Attempts to swap `.gguf`, edit `policy.toml`, disable `ultron-verify` | Read-only SquashFS, `root:root 0444`, zero swap CLI/HUD/tool endpoints, `SafetyGate` hard blocks | Low on live ISO; on persistent disk installs, relies on OS permissions |
| Malicious local browser tab | CSRF / Cross-Site WebSocket Hijacking against `127.0.0.1:8765` | Strict `Origin` validation, CORS lockdown, CSP, `X-Frame-Options: DENY`, optional `ULTRON_API_TOKEN` | Without `ULTRON_API_TOKEN`, same-host non-browser local processes running as `ultron` can still call localhost API |
| Unauthenticated voice / speaker playback | Replayed/synthesized audio saying "approve" | `source="voice"` is hard-rejected (`403`) from approving `confirm`-tier actions | Voice can still trigger `safe`-tier read/app-launch actions |
| **Compromised `root` user or offline physical disk attacker** | **Modifies both `ultron-llm.gguf` AND `manifest.sha256` (or rewrites entire SQLite audit chain)** | **NONE in v0.1 beyond read-only SquashFS.** | **HIGH if physical tamper resistance is required.** Requires UEFI Secure Boot + Ed25519-signed manifest + `dm-verity` root hash in signed initramfs + off-box audit anchors. |

## Explicit Honest Limitations
1. **SHA-256 checksums + `root:root 0444` do NOT protect against a compromised `root` user** or someone rewriting the ISO/disk offline.
2. **Audit hash-chain detects row edit/delete/reorder/truncation**, NOT full rewrite of the SQLite database from row 1 by someone holding write access to `/var/lib/ultron/ultron.db`.
3. **TOCTOU window:** `ultron-verify` validates files at boot before starting services; on live read-only SquashFS this window is negligible, while on writable installed filesystems `dm-verity` is required to close it completely.
4. **Recommended production roadmap:** Add Ed25519 manifest signature verified against a hardcoded public key in a signed binary, UEFI Secure Boot (MOK), and `dm-verity` SquashFS.
