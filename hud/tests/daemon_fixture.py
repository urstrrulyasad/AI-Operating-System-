"""Loopback-only daemon fixture for the compiled HUD; no real OS operations."""
import asyncio
import os
import socket
import tempfile
from functools import partial
from pathlib import Path

import uvicorn

from vision_daemon import agent as agent_module
from vision_daemon import main as daemon_module
from vision_daemon.config import VisionConfig, HudConfig, PolicyConfig
from vision_daemon.integrity import IntegrityReport
from vision_daemon.llm_client import LLMResponse
from vision_daemon.specialist_agents import SpecialistAgentRegistry


class FixtureModel:
    agent = None

    def __init__(self):
        self.reconnect_started = asyncio.Event()
        self.reconnect_release = asyncio.Event()
        self.unknown_started = asyncio.Event()
        self.unknown_release = asyncio.Event()

    async def health(self):
        return {"online": True, "model_id": "fixture", "preset": "fixture"}

    async def complete(self, messages):
        text = messages[-1]["content"]
        if text == "Explain a slow fixture.":
            await self.agent._inference_progress({
                "type": "inference_progress", "elapsed_ms": 1100, "chunks_received": 0,
            })
            await asyncio.Event().wait()
        if text == "Explain a reconnect fixture.":
            self.reconnect_started.set()
            await self.reconnect_release.wait()
            return LLMResponse({"type": "reply", "text": "Reconnected fixture answer."}, "{}")
        if text == "Perform unknown fixture approval.":
            return LLMResponse({
                "type": "tool_call", "name": "gui_click_element", "arguments": {"query": "Lost fixture receipt"},
            }, "{}")
        if text in {"Perform a fixture approval.", "Perform another fixture approval.",
                    "Perform a final fixture approval."}:
            return LLMResponse({
                "type": "tool_call", "name": "gui_click_element", "arguments": {"query": "Fixture button"},
            }, "{}")
        return LLMResponse({"type": "reply", "text": "Fixture reply."}, "{}")

    async def aclose(self):
        pass


async def unexpected_tool(*_args, **_kwargs):
    raise AssertionError("Real tool execution is disabled in this fixture")


def fixture_stats():
    return {
        "hostname": "fixture", "os": "fixture", "cpu_percent": 0, "cpu_cores_logical": 2,
        "cpu_cores_physical": 2, "ram_used_gb": 1, "ram_total_gb": 4, "ram_percent": 25,
        "disk_used_gb": 1, "disk_total_gb": 8, "disk_percent": 12.5, "uptime_minutes": 1,
    }


def main():
    # Allocate an ephemeral loopback port without taking over a running daemon.
    with socket.socket() as listener, tempfile.TemporaryDirectory(prefix="vision-hud-fixture-") as data:
        listener.bind(("127.0.0.1", 0))
        listener.listen(32)
        port = listener.getsockname()[1]
        os.environ["VISION_API_TOKEN"] = ""
        os.environ["VISION_SERVICE_MODE"] = "1"
        daemon_module.collect_system_stats = fixture_stats
        agent_module.collect_system_stats = fixture_stats
        agent_module.SpecialistAgentRegistry = partial(
            SpecialistAgentRegistry, which_fn=lambda _: None, include_desktop_apps=False,
        )
        repo = Path(__file__).resolve().parents[2]
        cfg = VisionConfig(data_dir=Path(data), hud=HudConfig(daemon_port=port),
                           policy=PolicyConfig(file=str(repo / "config" / "policy.toml")),
                           prompt_path=repo / "llm" / "prompts" / "system.md",
                           schema_path=repo / "llm" / "schemas" / "tool_call.schema.json",
                           gbnf_path=repo / "llm" / "schemas" / "tool_call.gbnf",
                           hud_dist_dir=repo / "hud" / "dist")
        assert (cfg.hud_dist_dir / "index.html").is_file(), "Build HUD before running fixture"
        model = FixtureModel()
        async def executor(operation, arguments):
            if operation != "gui_click_element":
                raise AssertionError("Unexpected fixture action")
            if arguments == {"query": "Lost fixture receipt"}:
                model.unknown_started.set()
                await model.unknown_release.wait()
                return {"ok": False, "outcome_unknown": True, "error": "Fixture receipt missing."}
            if arguments != {"query": "Fixture button"}:
                raise AssertionError("Unexpected fixture action")
            return {"ok": True, "clicked": "Fixture button"}

        app = daemon_module.create_app(cfg, llm_client=model, desktop_executor=executor,
                                       integrity_report=IntegrityReport(True, True, "fixture", "a" * 64, 7))
        model.agent = app.state.agent
        model.agent.registry.execute = unexpected_tool

        # Test-only signal: complete the synthetic reply only after the real
        # browser confirms it has disconnected. Avoid racing a brief fixed
        # inference delay on slower/shared CI hardware.
        @app.post("/api/_fixture/release-reconnect")
        async def release_reconnect():
            await asyncio.wait_for(model.reconnect_started.wait(), 3)
            model.reconnect_release.set()
            return {"ok": True}

        @app.post("/api/_fixture/unknown-started")
        async def unknown_started():
            await asyncio.wait_for(model.unknown_started.wait(), 3)
            return {"ok": True}

        @app.post("/api/_fixture/release-unknown")
        async def release_unknown():
            await asyncio.wait_for(model.unknown_started.wait(), 3)
            model.unknown_release.set()
            return {"ok": True}

        print(f"READY {port}", flush=True)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                               access_log=False, log_level="warning"))
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
