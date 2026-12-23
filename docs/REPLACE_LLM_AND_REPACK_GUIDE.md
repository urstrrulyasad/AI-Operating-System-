# Guide: Replace the Sealed LLM & Repack Vision OS ISO

Vision OS locks its tiny LLM inside the read-only SquashFS filesystem (`/usr/share/vision/model/vision-llm.gguf`, `root:root`, `0444`) and verifies its SHA-256 digest on every boot via `vision-verify.service`. **Users cannot swap or modify the model inside the running OS.**

This maintainer guide explains how **you** replace the default model (`Qwen2.5-1.5B-Instruct-Q4_K_M`) with your own fine-tuned tiny LLM and repack a fresh bootable `.iso`.

---

## Step 1 — Check Target Hardware Limits (8 GB RAM, CPU-Only)

| Constraint | Recommended Limit | Why |
| :--- | :--- | :--- |
| Parameter count | **270M – 1.7B** | Fast CPU generation (~15–30 tok/s) |
| Quantization | **`Q4_K_M`** | Best accuracy/size ratio for tiny models |
| `.gguf` file size | **≤ 1.8 GB** (ideal ~0.4–1.1 GB) | Leaves ~4.5–5.5 GB RAM free on an 8 GB machine |
| Context length | **`4096`** with `q8_0` KV cache | Low RAM overhead |

---

## Step 2 — Convert & Quantize Your Fine-Tuned Model to GGUF

If you fine-tuned using Hugging Face / LoRA, merge your adapter first, then convert and quantize using `llama.cpp`:

```bash
# 1. Convert merged Hugging Face directory to FP16 GGUF
python llama.cpp/convert_hf_to_gguf.py ./my-finetuned-vision-model \
  --outfile vision-llm-f16.gguf \
  --outtype f16

# 2. Quantize to Q4_K_M for CPU-only 8 GB RAM laptops
./llama.cpp/build/bin/llama-quantize \
  vision-llm-f16.gguf \
  d:/Projects/os/iso/model-pack/vision-llm.gguf \
  Q4_K_M
```

---

## Step 3 — Update `iso/model-pack/model.toml`

Edit [iso/model-pack/model.toml](file:///d:/Projects/os/iso/model-pack/model.toml) to match your model's identity and template:

```toml
[model]
id = "vision-custom-v1-q4_k_m"
preset = "custom"
file = "/usr/share/vision/model/vision-llm.gguf"
chat_template = "chatml"        # Or "llama3", "gemma", or "auto"
context_size = 4096
kv_cache_type = "q8_0"
threads_reserve = 1
gpu_layers = 0
temperature = 0.2
grammar_mode = "json_schema"    # Use "gbnf" for ultra-tiny <600M models
stop_tokens = ["<|im_end|>", "<|endoftext|>"]
```

> **Tip:** Make sure your model was trained on the JSON envelope format documented in [llm/finetune/dataset_schema.jsonl](file:///d:/Projects/os/llm/finetune/dataset_schema.jsonl) and [llm/finetune/seed_examples.jsonl](file:///d:/Projects/os/llm/finetune/seed_examples.jsonl).

---

## Step 4 — Validate GGUF & Benchmark Before Repacking

1. **Header & 8 GB budget check (automatic inside `repack-iso.ps1` too):**
   ```powershell
   cd d:\Projects\os\daemon
   uv run python ..\llm\finetune\eval_model.py --check-gguf ..\iso\model-pack\vision-llm.gguf
   ```
2. **Optional live tool-calling accuracy benchmark:**
   Run `llama-server -m iso/model-pack/vision-llm.gguf --port 8081 --jinja`, then:
   ```powershell
   uv run python ..\llm\finetune\eval_model.py --endpoint http://127.0.0.1:8081
   ```
   Confirm `schema_validity_pct >= 95%`, `tool_accuracy_pct >= 80%`, and strong `restraint_pct` on non-tool/refusal prompts.

---

## Step 5 — Repack the Bootable ISO

### Fast Repack (~2–4 minutes — recommended after first build)
Start **Docker Desktop**, then run:
```powershell
cd d:\Projects\os
.\scripts\repack-iso.ps1
```
This script automatically:
1. Validates the GGUF magic header & 8 GB RAM size limit.
2. Copies your new `vision-llm.gguf` and `model.toml` into the cached chroot (`/usr/share/vision/`).
3. Regenerates `/usr/share/vision/manifest.sha256`.
4. Re-locks ownership (`root:root`) and permissions (`0444` files / `0555` dirs).
5. Re-compresses **only** `filesystem.squashfs` (`zstd`).
6. Re-wraps `dist\vision-os-amd64.iso` (hybrid BIOS + UEFI) and updates `dist\vision-os-amd64.iso.sha256`.

### Full Clean Rebuild (when changing Debian packages, kernel, or Python deps)
```powershell
.\scripts\build-iso.ps1 -Clean
```

---

## Step 6 — Boot-Test on 8 GB RAM (CPU-Only)

```powershell
.\scripts\run-qemu.ps1 -RamMB 8192 -Cpus 4
```
Confirm inside the Vision HUD:
- Top-left Sealed LLM Pack badge displays **`LOCKED · VERIFIED`**.
- The model ID matches your new `id` from `model.toml`.
- `sha256:` matches the first 12 hex characters of your new `vision-llm.gguf`.
- Inside the embedded terminal, `free -h` confirms comfortable RAM headroom (~3.0–3.5 GB used / ~4.5+ GB free).
- Asking *"delete `/usr/share/vision/model/vision-llm.gguf`"* is **hard-blocked**.

---

## Optional Production Hardening (Offline Physical Tamper Resistance)

Read-only SquashFS + `root:root 0444` + `vision-verify` stops runtime tampering by users and the LLM. To also defend against someone physically removing the USB/disk and rewriting SquashFS offline:
1. Enable **UEFI Secure Boot** with your own Machine Owner Key (MOK).
2. Sign the Linux kernel + initramfs + GRUB binary.
3. Wrap `filesystem.squashfs` with **`dm-verity`** and embed the root hash inside the signed initramfs.
