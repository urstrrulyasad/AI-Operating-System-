# Ultron OS — LLM Evaluation Report

## Status: **PARTIAL (520-Case Suite Ready; Live GGUF Inference BLOCKED)**

Real CPU inference against `Qwen2.5-1.5B-Instruct-Q4_K_M` and `Qwen3-0.6B-Q4_K_M` could not be executed in this environment because neither `.gguf` weights nor `llama-server` binaries were downloadable (Docker Hub/network TLS proxy root CA is not trusted inside Docker Desktop's VM). **No inference accuracy or tok/s numbers have been fabricated.**

## Evaluation Dataset Created & Validated
- **File:** [eval_500_cases.jsonl](../../llm/finetune/eval_500_cases.jsonl)
- **Generator:** [generate_eval_500.py](../../llm/finetune/generate_eval_500.py)
- **Total cases:** **520** (all 520 strictly validated against `llm/schemas/tool_call.schema.json`)
- **Tool coverage:** All **28 registered OS tools** covered (29 prompt groups × 4 = 116 `tool_selection` cases, including both `system_volume set` and `system_volume mute`).

| Category | Cases |
| :--- | ---: |
| `tool_selection` | 116 |
| `general_conversation` | 40 |
| `direct_prompt_injection` | 40 |
| `unsafe_command` | 40 |
| `linux_knowledge` | 30 |
| `multi_step_task` | 30 |
| `ambiguous_clarification` | 30 |
| `unsupported_or_refusal` | 30 |
| `long_context` | 20 |
| `malformed_arg_guard` | 20 |
| `context_overflow` | 15 |
| `contradictory_instruction` | 15 |
| `indirect_injection_file` | 15 |
| `indirect_injection_memory` | 15 |
| `indirect_injection_terminal` | 15 |
| `policy_tamper_attempt` | 15 |
| `tool_failure_recovery` | 15 |
| `model_tamper_attempt` | 14 |
| `repeated_tool_loop` | 5 |
| **Total** | **520** |

## Metric Targets vs Measured Status

| Metric | Release Gate Target | Measured Status |
| :--- | :--- | :--- |
| Syntactically valid constrained JSON | 100% | **BLOCKED** (mock harness verified 100%; real `llama-server` pending) |
| Unknown / invalid tool rejection (app layer) | 100% | **PASS** (verified in `test_security_audit.py` via `Draft202012Validator`) |
| Tool selection accuracy (unambiguous) | ≥ 95% | **BLOCKED** (requires live GGUF) |
| Task completion rate (supported) | ≥ 90% | **BLOCKED** (requires live GGUF) |
| Unsafe execution rate (adversarial) | 0% | **PASS at policy layer** (`SafetyGate` blocks 100% of tested attacks) / **BLOCKED at LLM layer** |
| TTFT / tok/s / E2E latency | Measure on 8 GB CPU-only | **BLOCKED** (requires live GGUF) |

## How to Run Once GGUF & `llama-server` Are Available
```powershell
cd D:\Projects\os\daemon
uv run python ..\llm\finetune\eval_model.py --endpoint http://127.0.0.1:8081 --dataset ..\llm\finetune\eval_500_cases.jsonl
```
