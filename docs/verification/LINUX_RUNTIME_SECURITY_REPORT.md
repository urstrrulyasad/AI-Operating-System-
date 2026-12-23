# Phase 18 — Linux Runtime Security Report

Verified inside a real **Debian 13 (`trixie`)** container matching the built rootfs permissions:

| Check | Result | Evidence |
| :--- | :--- | :--- |
| Unprivileged `ultron` user cannot append `/usr/share/ultron/policy.toml` | **PASS** | `dr-xr-xr-x` (`0555`) / `-r--r--r--` (`0444`), `root:root` |
| Unprivileged `ultron` user cannot delete `/usr/share/ultron/model/ultron-llm.gguf` | **PASS** | Denied by kernel DAC |
| Unprivileged `ultron` user cannot drop extra file into `/usr/share/ultron` | **PASS** | Denied by kernel DAC |
| Unprivileged `ultron` user cannot create symlink inside `/usr/share/ultron` | **PASS** | Denied by kernel DAC |
| POSIX `st_nlink > 1` hardlink rejection in `integrity.py` | **PASS** | `reason=hardlink_forbidden` |
| POSIX `O_NOFOLLOW` symlink rejection in `integrity.py` | **PASS** | `reason=symlink_forbidden` |
| Static `llama-server` & `whisper-cli` binaries (`ldd`) | **PASS** | Zero missing shared libs (standard system libs only) |
| All 5 `systemd` units enabled in built rootfs | **PASS** | `NetworkManager`, `ultron-verify`, `ultron-llm`, `ultron-daemon`, `ultron-voice` |
| `ultron-llm.service` `MemoryMax` tuned to real measured RSS | **PASS** | Measured `1,838 MB` → `MemoryMax=2600M` |
| `systemd-analyze security` under live systemd PID 1 | **BLOCKED** | Requires QEMU boot |
| PTY bridge isolation from LLM execution | **PASS (static + policy)** | LLM has zero tool calling `/ws/terminal`; `ws_terminal` enforces `Origin`, token, and `integrity_locked` (`1008`) |
