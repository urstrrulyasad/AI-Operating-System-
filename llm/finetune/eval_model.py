"""Pre-flight validator & benchmark harness for Vision OS tiny LLMs.

Modes:
  1. Validate training/eval JSONL files against tool_call.schema.json:
     python eval_model.py --validate-data seed_examples.jsonl
  2. Score a live llama-server endpoint serving a candidate .gguf:
     python eval_model.py --endpoint http://127.0.0.1:8081 --dataset seed_examples.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SCHEMA = REPO_ROOT / "llm" / "schemas" / "tool_call.schema.json"
DEFAULT_PROMPT = REPO_ROOT / "llm" / "prompts" / "system.md"
DEFAULT_DATASET = Path(__file__).resolve().parent / "seed_examples.jsonl"
MAX_RECOMMENDED_GGUF_BYTES = 1_800_000_000  # 1.8 GB ceiling for 8 GB RAM CPU-only


def load_validator(schema_path: Path = DEFAULT_SCHEMA) -> Draft202012Validator:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
    return items


def validate_dataset(dataset_path: Path, schema_path: Path = DEFAULT_SCHEMA) -> tuple[bool, list[str]]:
    validator = load_validator(schema_path)
    items = load_jsonl(dataset_path)
    errors: list[str] = []
    if not items:
        return False, ["Dataset is empty."]
    for idx, item in enumerate(items, start=1):
        if "user" not in item or "expected" not in item:
            errors.append(f"Row {idx}: missing 'user' or 'expected' key.")
            continue
        expected = item["expected"]
        for err in validator.iter_errors(expected):
            errors.append(f"Row {idx} ({item['user'][:36]!r}): {err.message}")
    return len(errors) == 0, errors


def check_gguf_file(model_path: Path) -> dict[str, Any]:
    if not model_path.is_file():
        return {"ok": False, "error": f"Model file not found: {model_path}"}
    size = model_path.stat().st_size
    with model_path.open("rb") as fh:
        magic = fh.read(4)
    magic_ok = magic == b"GGUF"
    fits_8gb = size <= MAX_RECOMMENDED_GGUF_BYTES
    return {
        "ok": magic_ok and fits_8gb,
        "size_mb": round(size / (1024**2), 1),
        "magic_ok": magic_ok,
        "fits_8gb_budget": fits_8gb,
    }


def score_envelope(expected: dict[str, Any], actual: dict[str, Any], validator: Draft202012Validator) -> dict[str, bool]:
    schema_ok = validator.is_valid(actual)
    type_ok = actual.get("type") == expected.get("type")
    if expected.get("type") == "tool_call":
        tool_ok = type_ok and actual.get("name") == expected.get("name")
        restraint_ok = True
    else:
        tool_ok = type_ok
        restraint_ok = actual.get("type") == "reply"
    return {"schema_ok": schema_ok, "type_ok": type_ok, "tool_ok": tool_ok, "restraint_ok": restraint_ok}


def evaluate_endpoint(
    endpoint: str,
    dataset_path: Path = DEFAULT_DATASET,
    schema_path: Path = DEFAULT_SCHEMA,
    prompt_path: Path = DEFAULT_PROMPT,
) -> dict[str, Any]:
    validator = load_validator(schema_path)
    schema_obj = json.loads(schema_path.read_text(encoding="utf-8"))
    system_prompt = prompt_path.read_text(encoding="utf-8")
    examples = load_jsonl(dataset_path)

    totals = {"count": 0, "schema_ok": 0, "type_ok": 0, "tool_ok": 0, "restraint_cases": 0, "restraint_ok": 0}
    tps_samples: list[float] = []
    details: list[dict[str, Any]] = []

    with httpx.Client(timeout=60.0, trust_env=False) as client:
        for ex in examples:
            t0 = time.perf_counter()
            payload = {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": ex["user"]},
                ],
                "temperature": 0.0,
                "max_tokens": 256,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "VisionAgentEnvelope", "schema": schema_obj},
                },
            }
            resp = client.post(f"{endpoint.rstrip('/')}/v1/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()
            elapsed = max(0.001, time.perf_counter() - t0)
            content = (data["choices"][0]["message"]["content"] or "").strip()
            timings = data.get("timings") or {}
            tps = float(timings.get("predicted_per_second") or 0.0)
            if tps == 0.0 and data.get("usage", {}).get("completion_tokens"):
                tps = float(data["usage"]["completion_tokens"]) / elapsed
            if tps > 0:
                tps_samples.append(tps)

            try:
                actual = json.loads(content)
            except json.JSONDecodeError:
                actual = {"type": "invalid", "raw": content[:200]}

            scored = score_envelope(ex["expected"], actual, validator)
            totals["count"] += 1
            for k in ("schema_ok", "type_ok", "tool_ok"):
                if scored[k]:
                    totals[k] += 1
            if ex["expected"].get("type") == "reply":
                totals["restraint_cases"] += 1
                if scored["restraint_ok"]:
                    totals["restraint_ok"] += 1
            details.append({"user": ex["user"], **scored, "actual_type": actual.get("type"), "actual_name": actual.get("name")})

    n = max(1, totals["count"])
    rc = max(1, totals["restraint_cases"])
    return {
        "count": totals["count"],
        "schema_validity_pct": round(100.0 * totals["schema_ok"] / n, 1),
        "type_accuracy_pct": round(100.0 * totals["type_ok"] / n, 1),
        "tool_accuracy_pct": round(100.0 * totals["tool_ok"] / n, 1),
        "restraint_pct": round(100.0 * totals["restraint_ok"] / rc, 1),
        "avg_tokens_per_sec": round(sum(tps_samples) / len(tps_samples), 1) if tps_samples else 0.0,
        "details": details,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vision OS LLM dataset validator & endpoint evaluator")
    parser.add_argument("--validate-data", type=Path, help="Validate a JSONL dataset against tool_call.schema.json")
    parser.add_argument("--check-gguf", type=Path, help="Check GGUF header and 8 GB RAM size ceiling")
    parser.add_argument("--endpoint", type=str, help="Live llama-server base URL (e.g. http://127.0.0.1:8081)")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, help="Optional JSON path to write full per-case evaluation report")
    parser.add_argument("--limit", type=int, default=0, help="Optional max number of cases (0 = all)")
    args = parser.parse_args(argv)

    if args.check_gguf:
        res = check_gguf_file(args.check_gguf)
        print(json.dumps(res, indent=2))
        if not res["ok"]:
            return 1

    if args.validate_data:
        ok, errs = validate_dataset(args.validate_data)
        print(json.dumps({"ok": ok, "errors": errs}, indent=2))
        if not ok:
            return 1

    if args.endpoint:
        report = evaluate_endpoint(args.endpoint, dataset_path=args.dataset)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in report.items() if k != "details"}, indent=2))
        if report["schema_validity_pct"] < 95.0 or report["tool_accuracy_pct"] < 80.0:
            return 1

    if not any([args.check_gguf, args.validate_data, args.endpoint]):
        parser.print_help()
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
