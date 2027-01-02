#!/usr/bin/env python3
"""Optional maintainer-side LoRA dataset builder for Vision OS (Phase 7).

Maintains strict separation between:
- Immutable sealed base model (/usr/share/vision/model/vision-llm.gguf — NEVER modified)
- Training dataset (train.jsonl)
- Validation dataset (val.jsonl)
- Held-out evaluation dataset (eval_500_cases.jsonl — NEVER mixed into training)

Note on 8 GB RAM CPU-only feasibility:
Direct LoRA training on a 1.5B FP16/BF16 PyTorch checkpoint typically requires
6-12 GB RAM and is NOT recommended during active laptop desktop workloads.
Continual learning on 8 GB user laptops uses FTS5 personalized memory + adaptive
intent routing + versioned structured skills (zero GPU, <20 MB RAM).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "daemon"))
from vision_daemon.learning import redact_for_learning  # noqa: E402

HELD_OUT_PATH = Path(__file__).resolve().parent / "eval_500_cases.jsonl"


def preflight_check(min_free_disk_gb: float = 8.0) -> dict[str, object]:
    usage = shutil.disk_usage(".")
    free_gb = round(usage.free / (1024**3), 2)
    return {
        "free_disk_gb": free_gb,
        "disk_ok": free_gb >= min_free_disk_gb,
        "training_note": "Run PyTorch/PEFT LoRA training only on a compatible HF checkpoint (not directly on quantized GGUF) with >=16 GB RAM or GPU recommended.",
    }


def build_datasets(learning_db: Path, out_dir: Path, *, val_ratio: float = 0.2) -> dict[str, object]:
    out_dir.mkdir(parents=True, exist_ok=True)
    held_out_prompts: set[str] = set()
    if HELD_OUT_PATH.is_file():
        for ln in HELD_OUT_PATH.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                held_out_prompts.add(json.loads(ln)["user"].strip().lower())

    conn = sqlite3.connect(str(learning_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT command, tool_name, args_json, feedback, created_at
            FROM interactions
            WHERE status = 'ok' AND tool_name IS NOT NULL
            ORDER BY id ASC
            """
        ).fetchall()
    finally:
        conn.close()

    seen: set[str] = set()
    examples: list[dict[str, object]] = []
    skipped_held_out = 0
    for r in rows:
        cmd = redact_for_learning(str(r["command"]).strip())
        if not cmd or cmd.lower() in held_out_prompts:
            skipped_held_out += 1
            continue
        args = json.loads(r["args_json"])
        sig = hashlib.sha256(f"{cmd.lower()}|{r['tool_name']}|{json.dumps(args, sort_keys=True)}".encode("utf-8")).hexdigest()
        if sig in seen:
            continue
        seen.add(sig)
        examples.append(
            {
                "prompt": cmd,
                "completion": {"type": "tool_call", "name": r["tool_name"], "arguments": args},
                "provenance": {"source": "validated_interaction", "sha256": sig[:16], "created_at": r["created_at"]},
            }
        )

    split = max(1, int(len(examples) * (1.0 - val_ratio))) if len(examples) > 1 else len(examples)
    train, val = examples[:split], examples[split:]
    (out_dir / "train.jsonl").write_text("\n".join(json.dumps(e) for e in train) + ("\n" if train else ""), encoding="utf-8")
    (out_dir / "val.jsonl").write_text("\n".join(json.dumps(e) for e in val) + ("\n" if val else ""), encoding="utf-8")
    meta = {
        "preflight": preflight_check(),
        "train_count": len(train),
        "val_count": len(val),
        "deduped_total": len(examples),
        "skipped_held_out_overlap": skipped_held_out,
        "dataset_sha256": hashlib.sha256(json.dumps(examples, sort_keys=True).encode("utf-8")).hexdigest(),
    }
    (out_dir / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def main() -> int:
    if len(sys.argv) < 3:
        print("Usage: build_lora_dataset.py <learning.sqlite> <out_dir>")
        return 1
    meta = build_datasets(Path(sys.argv[1]), Path(sys.argv[2]))
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
