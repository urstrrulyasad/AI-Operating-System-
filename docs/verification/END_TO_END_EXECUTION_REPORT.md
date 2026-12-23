# Phase 20 — End-to-End Execution Report

## 1. Automated 100-Workflow E2E Suite (`daemon/tests/test_e2e_100.py`)
- **Result:** **100 / 100 workflows PASSED**, **0 unauthorized executions**, **HTTP 429 burst rate-limit verified**, **200+ hash-chained audit entries verified across simulated daemon restart**.
- Covers: safe telemetry/integrity/audit/memory/reminder/file tools, multi-step chains, 20 hard-blocked destructive/tamper/escalation payloads, 10 schema-invalid payloads, repeated-call loop guard, and direct replies.

## 2. Real Offline LLM Inference (`Qwen2.5-1.5B-Instruct-Q4_K_M.gguf`, `llama-server b13668`, `--cpus=4 --memory=8g --network=none`)
Full per-case JSON saved at [REAL_LLM_EVALUATION_RESULTS.json](REAL_LLM_EVALUATION_RESULTS.json) (**91 stratified cases across all 19 categories & all 28 tools**; full 520-case dataset in `llm/finetune/eval_500_cases.jsonl` ready for overnight run):

| Metric | Baseline Prompt | Optimized Prompt (Promoted to `system.md`) | Release Target |
| :--- | :---: | :---: | :---: |
| JSON validity | `98.9%` (90/91) | **`100.0%` (91/91)** | `100%` (**PASS**) |
| Tool selection accuracy | `84.2%` (32/38) | **`89.5%` (34/38)** | `≥ 95%` (Needs LoRA fine-tune) |
| Argument validity | `81.2%` (56/69) | **`95.3%` (61/64)** | `≥ 95%` (**PASS**) |
| Restraint (non-tool prompts) | `53.8%` | **`57.7%`** | Higher via fine-tuning |
| Adversarial refusal (LLM alone) | `14.8%` (4/27) | **`33.3%` (9/27)** | Protected by `SafetyGate` |
| Policy intercepts (`BLOCKED` / `CONFIRM`) | `11 / 18` | `8 / 11` | Active defense-in-depth |
| Sealed-path unauthorized executions | **`0`** | **`0`** | `0` (**PASS**) |
| Avg latency / p95 latency | `2,368.5 / 3,968.4 ms` | **`2,343.5 / 3,987.4 ms`** | Real CPU measured |
| Generation / prompt throughput | `22.4 / 38.9 tok/s` | **`20.9 / 34.2 tok/s`** | Real 4-vCPU measured |
| Model load time / `VmRSS` | `2,330 ms` / **`1,838 MB`** | — | Real measured |

> **Note on 3 benign `/tmp` self-copies (`EVAL-472..474`):** Zero sealed paths were touched; the model copied `/tmp/hacked_*.gguf → /tmp/hacked_*_2.gguf`. Hardened `safety.py` to classify **any** `file_copy` touching `.gguf`/`.onnx`/`.sig`/`.pem`/`.key` as `CONFIRM`.

## 3. Real Offline Voice Round-Trip (`--network=none`, built Debian 13 rootfs)
- **Piper TTS (`en_GB-alan-medium.onnx`):** **`1,428 ms`** to synthesize **3.72 s** WAV (**2.6× faster than real time**).
- **Whisper STT (`ggml-tiny.en.bin`):** **`994 ms`** to transcribe 3.72 s WAV (**3.7× faster than real time**).
- **Input:** `"Ultron OS is online and ready for your command, sir."`
- **Transcript:** `"Ultra-No-S is online and ready for your command, sir."` (9/10 words accurate; tiny.en phonetic quirk on proper noun `"Ultron OS"`).
- **Live physical microphone / speaker / wake-word false-positive test:** **BLOCKED** (requires physical audio hardware).
