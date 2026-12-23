# Phase 20 — Endurance & Soak Test Report

> **Honest reporting rule:** Short-duration tests are **never** extrapolated to 24-hour stability claims.

| Test Duration | Status | Measured Data / Reason |
| :--- | :--- | :--- |
| Short burst (`test_e2e_100.py`, 100 workflows + rate limit + restart) | **PASS** | Completed in `11.90 s`; zero errors; audit hash-chain valid across restart |
| 91-case continuous real `llama-server` eval (~3.6 min each, ×2 runs) | **PASS** | Zero crashes; steady `20.9–22.4 tok/s`, stable `1,838 MB` RSS |
| **1-hour continuous interaction test** | **BLOCKED** | Not executed in this session (requires booted QEMU VM) |
| **8-hour endurance test** | **BLOCKED** | Not executed in this session |
| **24-hour soak test** | **BLOCKED** | Not executed in this session |
| Disk-full / low-memory OOM stress test inside VM | **BLOCKED** | Requires disposable QEMU VM |
