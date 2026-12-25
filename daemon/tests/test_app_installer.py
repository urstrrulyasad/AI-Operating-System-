"""Tests for system-aware app installer, retry plan resolution, and SafetyGate approval."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest

from vision_daemon.agent import VisionAgent
from vision_daemon.app_installer import parse_install_intent, resolve_install_plan
from vision_daemon.config import load_config
from vision_daemon.integrity import IntegrityReport
from vision_daemon.memory import VisionMemory
from vision_daemon.safety import SafetyGate
from vision_daemon.tools import build_default_registry


class _DummyLLM:
    async def complete(self, messages):
        raise AssertionError("Install intent should not hit LLM directly.")


def test_parse_install_intent_valid_and_safe():
    assert parse_install_intent("install vs") == "vs"
    assert parse_install_intent("Please install VS Code.") == "VS Code"
    assert parse_install_intent("can you install vlc?") == "vlc"
    assert parse_install_intent("install vim; rm -rf /") is None
    assert parse_install_intent("install vim && whoami") is None
    assert parse_install_intent("sudo install vim") is None
    assert parse_install_intent("install $(evil)") is None
    assert parse_install_intent("install a and b") is None


def test_resolve_install_plan_aliases():
    vs = resolve_install_plan("vs")
    assert vs is not None and vs.flatpak_id == "com.visualstudio.code"
    sub = resolve_install_plan("sublime")
    assert sub is not None and sub.apt_pkg == "sublime-text" and sub.flatpak_id == "com.sublimetext.three"
    dk = resolve_install_plan("docker")
    assert dk is not None and dk.apt_pkg == "docker.io"
    assert resolve_install_plan("bad;cmd") is None
    assert resolve_install_plan("curl http://x") is None


@pytest.mark.asyncio
async def test_agent_install_requires_approval_and_blocks_voice(tmp_path: Path):
    cfg = load_config()
    reg = build_default_registry()
    safety = SafetyGate(cfg.policy.file, confirm_timeout_seconds=10)
    mem = VisionMemory(tmp_path / "m.sqlite")
    integ = IntegrityReport(
        verified=True,
        enforced=True,
        manifest_path="/usr/share/vision/manifest.sha256",
        manifest_hash="abc",
        checked_count=14,
    )
    events: list[dict] = []

    async def emit(ev: dict) -> None:
        events.append(ev)
        if ev.get("type") == "approval_request":
            aid = ev["approval"]["approval_id"]
            # Voice MUST NOT be able to approve software installs.
            assert safety.resolve_approval(aid, True, source="voice") is None
            # Explicit HUD approval succeeds.
            assert safety.resolve_approval(aid, True, source="hud") is not None

    agent = VisionAgent(cfg, _DummyLLM(), reg, safety, mem, integ, emit)
    # Keep prompt prefixes cacheable; current metrics must be obtained through tools.
    prompt = agent._build_system_prompt()
    assert "## Available Tools" in prompt
    assert "system_stats" in prompt
    assert "## Live System State" not in prompt
    assert agent._build_system_prompt() == prompt

    with patch("vision_daemon.agent.launch_install_terminal") as mock_launch:
        mock_launch.return_value = {
            "ok": True,
            "launched_terminal": True,
            "app": "Visual Studio Code",
            "summary": "Opened Terminal to install Visual Studio Code.",
        }
        res = await agent.handle_prompt("install vs", session_id="s1")

    assert res["ok"] is True
    assert mock_launch.call_count == 1
    assert any(e.get("type") == "approval_request" for e in events)
    assert any(e.get("type") == "approval_resolved" and e.get("status") == "approved" for e in events)
    assert "Visual Studio Code" in res["reply"]
