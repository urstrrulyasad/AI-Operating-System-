"""Vision OS CLI (`vision`).

Deliberately exposes NO model-swap, download, or policy-edit commands.
To replace the sealed LLM, follow docs/REPLACE_LLM_AND_REPACK_GUIDE.md.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import typer
from rich.console import Console
from rich.table import Table

from .config import load_config
from .integrity import verify_manifest
from .memory import VisionMemory

app = typer.Typer(name="vision", help="Vision OS local assistant CLI (sealed OS pack).", no_args_is_help=True)
console = Console()


def _daemon_url() -> str:
    cfg = load_config()
    return f"http://{cfg.hud.daemon_host}:{cfg.hud.daemon_port}"


@app.command()
def status() -> None:
    """Show Vision OS daemon, sealed model, integrity, and RAM status."""
    url = f"{_daemon_url()}/api/status"
    try:
        data = httpx.get(url, timeout=4.0).json()
    except Exception as exc:
        console.print(f"[red]vision-daemon offline[/red] ({exc})")
        raise typer.Exit(code=1)

    tbl = Table(title=f"Vision OS v{data['version']} — Status")
    tbl.add_column("Field", style="cyan")
    tbl.add_column("Value")
    tbl.add_row("Model ID (LOCKED)", data["model"]["id"])
    tbl.add_row("LLM Online", str(data["model"]["online"]))
    tbl.add_row("Integrity Verified", f"{data['integrity']['verified']} ({data['integrity']['model_sha256_short']})")
    tbl.add_row("Integrity Mode", data["integrity"]["mode"])
    tbl.add_row("Tools Registered", str(data["tools_count"]))
    tbl.add_row("Audit Chain Valid", f"{data['audit_chain_valid']} ({data['audit_entries']} entries)")
    stats = data["stats"]
    tbl.add_row("CPU / RAM", f"{stats['cpu_percent']}% / {stats['ram_used_gb']} / {stats['ram_total_gb']} GB ({stats['ram_percent']}%)")
    tbl.add_row("Voice State", data["voice"]["state"])
    console.print(tbl)


@app.command()
def verify() -> None:
    """Verify SHA-256 integrity of the sealed /usr/share/vision OS pack."""
    cfg = load_config()
    report = verify_manifest(Path(cfg.integrity.manifest_file), enforce=cfg.integrity.enforce)
    console.print_json(data=report.to_dict())
    if not report.verified:
        raise typer.Exit(code=1)


@app.command()
def ask(prompt: str = typer.Argument(..., help="Command or question for Vision")) -> None:
    """Send a task or question to Vision OS."""
    url = f"{_daemon_url()}/api/ask"
    try:
        resp = httpx.post(url, json={"text": prompt, "source": "cli"}, timeout=90.0)
        data = resp.json()
    except Exception as exc:
        console.print(f"[red]Failed to reach vision-daemon:[/red] {exc}")
        raise typer.Exit(code=1)

    console.print(f"[bold red]Vision:[/bold red] {data.get('reply', '')}")
    if data.get("steps"):
        for step in data["steps"]:
            console.print(f"  [dim]step {step['step']} · {step['tool']} [{step['tier']}/{step['status']}][/dim]")
    if not data.get("ok"):
        raise typer.Exit(code=1)


@app.command()
def tasks() -> None:
    """List pending scheduled reminders."""
    cfg = load_config()
    mem = VisionMemory(cfg.data_dir / "vision.db")
    items = mem.list_reminders(status="pending")
    if not items:
        console.print("No pending reminders.")
        return
    tbl = Table(title="Pending Reminders")
    tbl.add_column("ID")
    tbl.add_column("Title")
    tbl.add_column("Due (epoch)")
    for r in items:
        tbl.add_row(str(r["id"]), r["title"], f"{r['due_at']:.0f}")
    console.print(tbl)


@app.command()
def audit(limit: int = typer.Option(20, "--limit", "-n", help="Number of entries")) -> None:
    """Show recent audit log entries and verify hash chain."""
    cfg = load_config()
    mem = VisionMemory(cfg.data_dir / "vision.db")
    ok, count = mem.verify_audit_chain()
    console.print(f"Audit chain valid: [bold]{ok}[/bold] ({count} total entries)")
    for entry in mem.list_audit(limit=limit):
        console.print(
            f"#{entry['id']} [{entry['event_type']}] {entry.get('tool_name') or '-'} "
            f"tier={entry.get('risk_tier') or '-'} decision={entry.get('decision') or '-'} "
            f"hash={entry['entry_hash'][:10]}"
        )


@app.command()
def doctor() -> None:
    """Run local health diagnostics for Vision OS."""
    cfg = load_config()
    checks = {
        "config_path": str(cfg.source_path),
        "config_exists": cfg.source_path.is_file(),
        "policy_exists": Path(cfg.policy.file).is_file(),
        "prompt_exists": cfg.prompt_path.is_file(),
        "schema_exists": cfg.schema_path.is_file(),
        "gbnf_exists": cfg.gbnf_path.is_file(),
        "model_file": cfg.model.file,
        "model_exists": Path(cfg.model.file).is_file(),
        "hud_built": (cfg.hud_dist_dir / "index.html").is_file(),
    }
    console.print(json.dumps(checks, indent=2))
    if not all([checks["policy_exists"], checks["prompt_exists"], checks["schema_exists"], checks["gbnf_exists"]]):
        sys.exit(1)
