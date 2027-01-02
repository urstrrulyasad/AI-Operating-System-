import json
import sqlite3
import time
import tomllib
from pathlib import Path

from typer.testing import CliRunner

from vision_daemon.cli import app as cli_app
from vision_daemon.memory import VisionMemory
from vision_daemon.tools import build_default_registry

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_tool_registry_matches_policy_schema_and_gbnf() -> None:
    reg = build_default_registry()
    reg_names = set(reg.names())

    # Sealed policy must list every registered tool.
    policy = tomllib.loads((REPO_ROOT / "config" / "policy.toml").read_text(encoding="utf-8"))
    policy_names = set(policy["tool_tiers"].keys())
    assert reg_names == policy_names, f"Mismatch policy vs registry: {reg_names ^ policy_names}"

    # JSON schema enum must match every registered tool.
    schema = json.loads((REPO_ROOT / "llm" / "schemas" / "tool_call.schema.json").read_text(encoding="utf-8"))
    enum_names = set(schema["oneOf"][0]["properties"]["name"]["enum"])
    assert reg_names == enum_names, f"Mismatch schema vs registry: {reg_names ^ enum_names}"

    # GBNF grammar must contain every registered tool name.
    gbnf = (REPO_ROOT / "llm" / "schemas" / "tool_call.gbnf").read_text(encoding="utf-8")
    for name in reg_names:
        assert f'"{name}"' in gbnf, f"Missing tool in GBNF: {name}"

    # No runtime model-swap or policy-edit tools allowed!
    forbidden = {"model_swap", "model_load", "model_use", "policy_edit", "policy_disable"}
    assert reg_names.isdisjoint(forbidden)


def test_cli_has_no_model_swap_command() -> None:
    runner = CliRunner()
    res = runner.invoke(cli_app, ["--help"])
    assert res.exit_code == 0
    assert "model" not in res.output.lower().split()
    assert "verify" in res.output


def test_memory_notes_reminders_and_audit_chain(tmp_path: Path) -> None:
    db = tmp_path / "vision.db"
    mem = VisionMemory(db)

    mem.add_message("s1", "user", "hello")
    mem.add_message("s1", "assistant", "hi")
    assert len(mem.get_history("s1")) == 2

    mem.save_note("editor", "neovim")
    assert mem.recall_note("EDITOR")["value"] == "neovim"
    assert len(mem.list_notes("neo")) == 1

    r1 = mem.create_reminder("Drink water", time.time() - 5)
    due = mem.pop_due_reminders()
    assert len(due) == 1 and due[0]["id"] == r1["id"]

    r2 = mem.create_reminder("Stand up", time.time() + 600)
    assert mem.cancel_reminder(r2["id"]) is True

    mem.record_audit("tool_call", {"ok": True}, tool_name="system_stats", risk_tier="safe", decision="executed")
    mem.record_audit("tool_call", {"ok": False}, tool_name="shell_exec", risk_tier="blocked", decision="blocked")
    valid, count = mem.verify_audit_chain()
    assert valid is True and count == 2

    # Tamper with SQLite audit row directly -> chain verification must catch it!
    conn = sqlite3.connect(str(db))
    conn.execute("UPDATE audit_log SET decision = 'tampered' WHERE id = 1")
    conn.commit()
    conn.close()
    valid_after, bad_id = mem.verify_audit_chain()
    assert valid_after is False and bad_id == 1


def test_prompt_examples_match_live_registry():
    import re
    from jsonschema import Draft202012Validator
    registry = build_default_registry()
    prompt = (REPO_ROOT / "llm/prompts/system.md").read_text()
    examples = re.findall(r"^- (\w+) (\{.*\})$", prompt, re.M)
    assert len(examples) >= 8
    for name, args in examples:
        spec = registry.get(name)
        assert spec is not None
        Draft202012Validator(spec.parameters).validate(json.loads(args))
    catalog = registry.prompt_catalog()
    assert "system_volume(action*:" in catalog or "system_volume(action:" in catalog
    assert "I cannot perform that restricted operation" in prompt
