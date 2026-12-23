# Troubleshooting

| Symptom | Cause & Fix |
| :--- | :--- |
| `docker pull debian:trixie`: `x509: certificate signed by unknown authority` | Corporate/proxy HTTPS root CA not trusted inside Docker VM. Import your authorized root CA; never disable TLS checks. |
| `curl: (60) SEC_E_UNTRUSTED_ROOT` on Windows | Download models via `scripts/build-iso.ps1` (runs inside Debian 13 container CA store). |
| `vision-verify` exits `1` on boot | Sealed file in `/usr/share/vision/` failed SHA-256 or Ed25519 signature check; AI execution stays locked (`HTTP 423`). Rebuild/reflash clean ISO. |
| `HTTP 429 Too Many Requests` | Sliding-window rate limit (60 req/min on `/api/ask`) triggered; wait 60s. |
| Voice reports `HEADLESS` | No `/dev/snd` capture device detected (normal in default QEMU without audio passthrough). Text HUD continues normally. |
| `reconstruct-iso` refuses to overwrite | Target ISO already exists; remove/rename the old file or pass a different output path. |
