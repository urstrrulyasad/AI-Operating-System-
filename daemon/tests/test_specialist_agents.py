"""Tests for auto-discovered SpecialistAgentRegistry and task routing."""

from __future__ import annotations

from vision_daemon.specialist_agents import SpecialistAgentRegistry


def test_builtin_agents_always_present():
    reg = SpecialistAgentRegistry(which_fn=lambda _: None, include_desktop_apps=False)
    ids = {a.agent_id for a in reg.list_agents()}
    assert "unix_admin" in ids
    assert "spreadsheet_expert" in ids
    assert "java_lead" not in ids
    assert "docker_expert" not in ids


def test_dynamic_agent_created_when_tool_installed():
    installed = set()
    reg = SpecialistAgentRegistry(which_fn=lambda b: f"/usr/bin/{b}" if b in installed else None, include_desktop_apps=False)

    assert reg.select_specialist("Write a Spring Boot REST API in Java").agent_id == "vision_core"

    # Simulate installing Java, Docker, PostgreSQL, and Angular
    installed.update({"java", "docker", "psql", "ng"})
    reg.refresh()

    assert reg.select_specialist("Write a Spring Boot REST API in Java").agent_id == "java_lead"
    assert reg.select_specialist("Fix my Dockerfile compose stack").agent_id == "docker_expert"
    assert reg.select_specialist("Optimize this PostgreSQL SQL query index").agent_id == "database_lead"
    assert reg.select_specialist("Build an Angular RxJS service").agent_id == "angular_lead"
    assert reg.select_specialist("Sum column B in my Excel spreadsheet").agent_id == "spreadsheet_expert"
    assert reg.select_specialist("Check systemd service permissions on Linux").agent_id == "unix_admin"
