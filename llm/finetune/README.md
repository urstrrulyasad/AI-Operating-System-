# Fine-Tuning a Custom Tiny LLM for Vision OS

When you're ready to replace the default baked-in model (`Qwen2.5-1.5B-Instruct-Q4_K_M`) with your own trained tiny LLM:

## 1. Format Your Dataset
Use `dataset_schema.jsonl` and `seed_examples.jsonl` as templates. Every assistant turn **must** be a single JSON object matching `../schemas/tool_call.schema.json`:
- Tool call: `{"type":"tool_call","name":"<tool_name>","arguments":{...},"thought":"..."}`
- Direct reply: `{"type":"reply","text":"<concise spoken-friendly reply>"}`

Validate your dataset before training:
```powershell
cd d:\Projects\os\llm\finetune
uv run --with jsonschema --with httpx python eval_model.py --validate-data seed_examples.jsonl
```

## 2. Target Hardware Envelope (8 GB RAM, CPU-Only)
- Parameter budget: **270M – 1.7B** (ideal: `0.6B–1.5B`)
- Quantization: **`Q4_K_M`** (keeps `.gguf` ≤ ~1.1 GB and runtime RAM ≤ 1.8 GB including KV cache)
- Context length: **`4096`** tokens

## 3. Convert & Quantize to GGUF
```bash
python llama.cpp/convert_hf_to_gguf.py ./my-merged-hf-model --outfile vision-llm-f16.gguf --outtype f16
llama-quantize vision-llm-f16.gguf iso/model-pack/vision-llm.gguf Q4_K_M
```

## 4. Evaluate Before Repacking
Start `llama-server` on your new `.gguf`, then score accuracy, restraint, JSON validity, and speed:
```powershell
python eval_model.py --endpoint http://127.0.0.1:8081 --dataset seed_examples.jsonl
```

## 5. Seal & Repack ISO
Follow [docs/REPLACE_LLM_AND_REPACK_GUIDE.md](../../docs/REPLACE_LLM_AND_REPACK_GUIDE.md) and run `.\scripts\repack-iso.ps1`.
