"""Vision OS FastAPI + WebSocket daemon & static HUD server.

Security hardening:
- Deliberately exposes NO endpoints to swap models, edit policy, or touch `/usr/share/vision/`.
- Disables OpenAPI/Swagger docs when sealed (`integrity.enforce=True`).
- Enforces strict `is_relative_to()` static traversal guard, WebSocket Origin validation,
  optional `VISION_API_TOKEN` constant-time auth, body-size limits (1 MiB), sliding-window
  rate limiting, CSP/security headers, and HTTP 423 Locked when sealed integrity fails.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .agent import VisionAgent
from .config import VisionConfig, load_config
from .desktop_broker import DesktopBroker
from .integrity import IntegrityReport, verify_manifest
from .learning import LearningEngine
from .llm_client import LlamaServerClient
from .memory import VisionMemory
from .pty_bridge import handle_terminal_ws
from .safety import SafetyGate
from .scheduler import VisionScheduler
from .task_progress import TaskProgress
from .tools import build_default_registry
from .tools.system import collect_system_stats

logger = logging.getLogger("vision.daemon")

MAX_BODY_BYTES = 1024 * 1024  # 1 MiB request cap
RATE_LIMIT_PER_MIN = 60
MAX_PENDING_PROMPTS = 4  # one running plus queued work, across all entry points
ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def _local_transport(hostname: str | None, client_host: str | None) -> bool:
    # Starlette's in-process test transport uses this synthetic host pair.
    if client_host == "testclient" and hostname in ALLOWED_LOCAL_HOSTS | {"testserver", "testclient"}:
        return True
    return hostname in ALLOWED_LOCAL_HOSTS and client_host in ALLOWED_LOCAL_HOSTS


class AskRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    session_id: str = Field(default="default", min_length=1, max_length=64)
    source: str = Field(default="text", pattern=r"^(text|voice|cli)$")


class VoiceTaskRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    replace_current: bool = False


class ApprovalDecisionRequest(BaseModel):
    approved: bool
    session_id: str = Field(default="default", min_length=1, max_length=64)
    source: str = Field(default="hud", pattern=r"^(hud|cli|voice)$")


class VoiceEventRequest(BaseModel):
    playback_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    state: str = Field(..., max_length=32)
    transcript: str | None = Field(default=None, max_length=2000)
    message: str | None = Field(default=None, max_length=500)
    audio_available: bool | None = None


class LearningSettingsRequest(BaseModel):
    enabled: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=365)
    idle_learning: bool | None = None


class SkillStatusRequest(BaseModel):
    status: str = Field(..., pattern=r"^(approved|disabled|rejected)$")


class _SnapshotReader:
    """One in-flight blocking read per diagnostic category.

    Concurrent HUD refreshes share only a read already in progress. No
    completed snapshot is cached; cancelled waiters cannot spawn duplicate
    worker threads or cancel another caller's read.
    """

    def __init__(self, read: Callable[[], Any]) -> None:
        self._read = read
        self._pending: asyncio.Task | None = None

    async def get(self) -> Any:
        if self._pending is None or self._pending.done():
            self._pending = asyncio.create_task(asyncio.to_thread(self._read))
            self._pending.add_done_callback(self._finished)
        return await asyncio.shield(self._pending)

    def _finished(self, task: asyncio.Task) -> None:
        if self._pending is task:
            self._pending = None
        # Retrieve exceptions even if every waiting request disconnected.
        if not task.cancelled():
            task.exception()


class ConnectionManager:
    def __init__(self) -> None:
        self._clients: dict[WebSocket, str] = {}
        self._hello_ready: dict[WebSocket, asyncio.Event] = {}

    async def connect(self, ws: WebSocket, session_id: str = "default",
                      hello: Callable[[], dict[str, Any]] | None = None) -> None:
        await ws.accept()
        # Register before taking the snapshot so concurrent task events are
        # not lost, but don't deliver them ahead of the initial hello.
        ready = asyncio.Event()
        self._clients[ws] = session_id
        self._hello_ready[ws] = ready
        try:
            if hello is not None:
                async with asyncio.timeout(0.1):
                    await ws.send_json(hello())
            ready.set()
        except asyncio.CancelledError:
            self.disconnect(ws)
            raise
        except Exception:
            await self._drop_slow(ws)
            raise

    def disconnect(self, ws: WebSocket) -> str | None:
        owner = self._clients.pop(ws, None)
        ready = self._hello_ready.pop(ws, None)
        if ready is not None:
            ready.set()  # Wake concurrent deliveries so they skip this socket.
        return owner

    def has_clients(self) -> bool:
        return bool(self._clients)

    async def _drop_slow(self, ws: WebSocket) -> None:
        if self.disconnect(ws) is None:
            return
        # Let a stalled HUD reconnect and request the mirrored state.
        # Closing the socket itself must not block task execution either.
        try:
            async with asyncio.timeout(0.025):
                await ws.close(code=1013)
        except Exception:
            pass

    async def broadcast(self, event: dict[str, Any], *, session_id: str | None = None) -> None:
        async def send(ws: WebSocket) -> None:
            ready = self._hello_ready.get(ws)
            if ready is None:
                return
            try:
                # Waiting for hello consumes the same bounded local delivery
                # budget; a dead new HUD cannot delay generation indefinitely.
                async with asyncio.timeout(0.1):
                    await ready.wait()
                    if ws not in self._clients:
                        return
                    await ws.send_json(event)
            except Exception:
                await self._drop_slow(ws)

        targets = [ws for ws, owner in list(self._clients.items())
                   if session_id is None or owner == session_id]
        await asyncio.gather(*(send(ws) for ws in targets))


def _allowed_origins(cfg: VisionConfig) -> set[str]:
    origins = {
        f"http://127.0.0.1:{cfg.hud.daemon_port}",
        f"http://localhost:{cfg.hud.daemon_port}",
    }
    if not cfg.integrity.enforce:
        origins.update({"http://127.0.0.1:5173", "http://localhost:5173"})
    return origins


def _origin_ok(origin: str | None, allowed: set[str]) -> bool:
    if origin is None or origin == "":
        return True  # Non-browser local CLI/service requests have no Origin header
    return origin in allowed


def create_app(
    config: VisionConfig | None = None,
    *,
    llm_client: LlamaServerClient | None = None,
    integrity_report: IntegrityReport | None = None,
    desktop_executor=None,
) -> FastAPI:
    cfg = config or load_config()
    integrity = integrity_report or verify_manifest(
        Path(cfg.integrity.manifest_file),
        enforce=cfg.integrity.enforce,
    )
    api_token = os.environ.get("VISION_API_TOKEN", "").strip()
    allowed_origins = _allowed_origins(cfg)
    rate_buckets: deque[float] = deque()
    voice_tasks: dict[str, asyncio.Task] = {}
    pending_prompts: set[asyncio.Task] = set()

    memory = VisionMemory(cfg.data_dir / "vision.db")
    safety = SafetyGate(cfg.policy.file, confirm_timeout_seconds=cfg.policy.confirm_timeout_seconds)
    registry = build_default_registry()
    learning = LearningEngine(cfg.data_dir / "learning.sqlite", registry, safety)
    llm = llm_client or LlamaServerClient(cfg)
    ws_manager = ConnectionManager()
    progress = TaskProgress()
    progress_changed = asyncio.Condition()
    # Physical telemetry sampling and full audit rehashing can block on
    # hardware/SQLite, so leave the inference/control event loop available.
    stats_reader = _SnapshotReader(lambda: collect_system_stats())
    # A verification and its recent rows share one SQLite read snapshot.
    audit_reader = _SnapshotReader(lambda: memory.audit_snapshot(limit=200))

    async def emit_task_event(event: dict[str, Any]) -> None:
        async with progress_changed:
            before = progress.state
            progress.observe(event)
            if event.get("type") == "reply" and event.get("outcome_unknown") is True:
                notice = progress.receipt_warning(str(event.get("session_id", "default")))
                if notice is not None:
                    event = {**event, "receipt_warning": notice}
            if progress.state != before:
                progress_changed.notify_all()
        # Integrity/telemetry are global system signals. Task contents and approvals
        # must only go to the originating conversation.
        await ws_manager.broadcast(event, session_id=str(event.get("session_id", "default")))
    mute_marker = cfg.data_dir / "voice-muted"
    voice_status: dict[str, Any] = {
        "enabled": cfg.voice.enabled,
        "playback_id": None,
        "state": "idle",
        "message": None,
        "wake_word": cfg.voice.wake_word,
        "audio_available": False,
        "muted": mute_marker.exists() or mute_marker.is_symlink(),
    }

    async def _on_reminder(rem: dict[str, Any]) -> None:
        await ws_manager.broadcast({"type": "reminder", "reminder": rem})

    async def _on_idle_learning() -> None:
        if learning.get_settings().get("idle_learning"):
            learning.prune_expired()
            learning.discover_skill_candidates(min_repeats=2)

    scheduler = VisionScheduler(memory, _on_reminder, on_idle_learning=_on_idle_learning)
    broker = DesktopBroker() if os.environ.get("VISION_SERVICE_MODE") == "1" and desktop_executor is None else None
    agent = VisionAgent(cfg, llm, registry, safety, memory, integrity, emit_task_event,
                        learning=learning, desktop_executor=desktop_executor or (broker.execute if broker else None))

    async def _telemetry_loop() -> None:
        while True:
            try:
                progress.expire_receipt_warning()
                if ws_manager.has_clients():
                    await ws_manager.broadcast({"type": "telemetry", "stats": await stats_reader.get()})
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Telemetry tick failed: %s", exc)
            await asyncio.sleep(2.0)

    def _require_token_ok(supplied: str | None) -> bool:
        if not api_token:
            return True
        return bool(supplied) and hmac.compare_digest(supplied, api_token)

    def _integrity_locked() -> bool:
        return not integrity.verified and integrity.enforced

    def prompt_rejection(*, replace: bool = False) -> tuple[int, str] | None:
        # Admit synchronously before scheduling a coroutine, so simultaneous HUD,
        # CLI and voice requests cannot build an unbounded queue behind the agent.
        now = time.monotonic()
        while rate_buckets and now - rate_buckets[0] > 60:
            rate_buckets.popleft()
        if len(rate_buckets) >= RATE_LIMIT_PER_MIN:
            return 429, "Rate limit exceeded."
        # Reserve one slot for an explicit voice replacement at normal capacity.
        if sum(not task.done() for task in pending_prompts) >= MAX_PENDING_PROMPTS + int(replace):
            return 409, "Vision is busy. Stop current task or try again shortly."
        return None

    def start_prompt(text: str, *, session_id: str = "default", source: str = "text") -> asyncio.Task:
        rate_buckets.append(time.monotonic())
        task = asyncio.create_task(agent.handle_prompt(
            text, session_id=session_id, source=source, request_generation=agent.generation,
        ))
        pending_prompts.add(task)

        def finished(done: asyncio.Task) -> None:
            pending_prompts.discard(done)
            if not done.cancelled():
                # Retrieve errors from background HUD tasks even if the HUD left.
                if done.exception() is not None:
                    logger.warning("Assistant task ended unexpectedly.")

        task.add_done_callback(finished)
        return task

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        memory.record_audit(
            "daemon_start",
            {
                "version": __version__,
                "model_id": cfg.model.id,
                "integrity_verified": integrity.verified,
                "integrity_mode": integrity.mode,
                "db_recovered": memory.recovered_from_corruption,
            },
            decision="started" if integrity.verified else "integrity_failed",
        )
        if broker is not None and integrity.verified:
            try:
                await broker.start()
            except OSError:
                logger.exception("Desktop broker startup failed; desktop actions unavailable")
        scheduler.start()
        tel_task = asyncio.create_task(_telemetry_loop(), name="vision-telemetry")
        try:
            yield
        finally:
            tel_task.cancel()
            await asyncio.gather(tel_task, return_exceptions=True)
            agent.cancel()
            if pending_prompts:
                await asyncio.gather(*pending_prompts, return_exceptions=True)
            try:
                await scheduler.stop()
                if broker is not None:
                    await broker.close()
            finally:
                if isinstance(llm, LlamaServerClient):
                    await llm.aclose()

    docs_enabled = not cfg.integrity.enforce
    app = FastAPI(
        title="Vision OS Daemon",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=sorted(allowed_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Vision-Token"],
    )

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        client_host = request.client.host if request.client else ""
        if not _local_transport(request.url.hostname, client_host):
            return JSONResponse(status_code=403, content={"detail": "Localhost access only."})

        origin = request.headers.get("origin")
        if origin and not _origin_ok(origin, allowed_origins):
            return JSONResponse(status_code=403, content={"detail": "Cross-origin request denied."})

        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > MAX_BODY_BYTES:
                    return JSONResponse(status_code=413, content={"detail": "Request body too large."})
            except ValueError:
                return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length."})

        if api_token and request.url.path.startswith("/api/") and request.url.path not in {"/api/verify"}:
            if not _require_token_ok(request.headers.get("x-vision-token")):
                return JSONResponse(status_code=401, content={"detail": "Invalid or missing X-Vision-Token."})

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self' ws://127.0.0.1:* ws://localhost:*; img-src 'self' data:; object-src 'none';"
        )
        return response

    app.state.vision_config = cfg
    app.state.integrity = integrity
    app.state.safety = safety
    app.state.memory = memory
    app.state.registry = registry
    app.state.agent = agent
    app.state.voice_status = voice_status

    @app.get("/api/status")
    async def api_status() -> dict[str, Any]:
        llm_health = await llm.health()
        (audit_ok, audit_count, _entries), stats = await asyncio.gather(audit_reader.get(), stats_reader.get())
        return {
            "version": __version__,
            "model": {
                "id": cfg.model.id,
                "preset": cfg.model.preset,
                "context_size": cfg.model.context_size,
                "locked": True,
                "online": bool(llm_health.get("online")),
            },
            "integrity": integrity.to_dict(),
            "voice": voice_status,
            "hud_theme": cfg.hud.theme,
            "tools_count": len(registry.names()),
            "audit_chain_valid": audit_ok,
            "audit_entries": audit_count,
            "stats": stats,
        }

    @app.get("/api/task-progress")
    async def api_task_progress() -> dict[str, Any]:
        # The native bar needs only lifecycle state, not the user's task text.
        return {"state": progress.state}

    @app.get("/api/task-status-stream")
    async def api_task_status_stream(request: Request) -> StreamingResponse:
        # The native top bar sees only a small global lifecycle signal. No
        # request, tool names, step counts, inference values or results.
        async def events():
            last = None
            while not await request.is_disconnected():
                async with progress_changed:
                    if last == progress.state:
                        try:
                            await asyncio.wait_for(progress_changed.wait_for(lambda: last != progress.state), 15)
                        except TimeoutError:
                            pass
                    state = progress.state
                if state != last:
                    last = state
                    yield f"data: {state}\n\n"
                else:
                    yield ": heartbeat\n\n"
        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/api/desktop/normal-mode")
    async def api_normal_mode(request: Request) -> dict[str, Any]:
        # This is a UI-only action, not an LLM tool or arbitrary program launch.
        # Require the installed same-origin HUD; preserve the existing token checks.
        if request.headers.get("origin") not in allowed_origins:
            raise HTTPException(status_code=403, detail="Switch modes from the local Vision HUD or desktop bar.")
        if _integrity_locked():
            raise HTTPException(status_code=423, detail="Use the native desktop bar to switch modes.")
        executor = desktop_executor or (broker.execute if broker else None)
        if executor is None:
            raise HTTPException(status_code=503, detail="Native desktop unavailable. Use the desktop bar or Super+N.")
        result = await executor("desktop_normal_mode", {})
        if not result.get("ok"):
            raise HTTPException(status_code=503, detail="Could not minimize the HUD. Use Super+N or the desktop bar.")
        return {"ok": True}

    @app.get("/api/verify")
    async def api_verify() -> dict[str, Any]:
        return integrity.to_dict()

    @app.get("/api/tools")
    async def api_tools() -> dict[str, Any]:
        return {"tools": registry.export_schemas()}

    @app.get("/api/history")
    async def api_history(session_id: str = "default", limit: int = 30) -> dict[str, Any]:
        return {"messages": memory.get_history(session_id, limit=min(100, max(1, limit)))}

    @app.get("/api/reminders")
    async def api_reminders(status: str = "pending") -> dict[str, Any]:
        return {"reminders": memory.list_reminders(status=status if status != "all" else None)}

    @app.get("/api/audit")
    async def api_audit(limit: int = 40) -> dict[str, Any]:
        ok_chain, count, entries = await audit_reader.get()
        return {
            "chain_valid": ok_chain,
            "total_entries": count,
            "entries": entries[:min(200, max(1, limit))],
        }

    @app.get("/api/approvals")
    async def api_approvals(session_id: str | None = None) -> dict[str, Any]:
        return {"pending": safety.list_pending(session_id=session_id)}

    @app.post("/api/approvals/{approval_id}")
    async def api_resolve_approval(approval_id: str, body: ApprovalDecisionRequest) -> dict[str, Any]:
        if _integrity_locked():
            raise HTTPException(status_code=423, detail="Sealed OS pack integrity check failed.")
        if body.approved and body.source == "voice":
            raise HTTPException(status_code=403, detail="Voice commands cannot approve confirm-tier actions.")
        pending = safety.resolve_approval(
            approval_id,
            body.approved,
            session_id=body.session_id,
            source=body.source,
        )
        if not pending:
            raise HTTPException(status_code=404, detail="Approval not found, expired, wrong session, or already resolved.")
        return {"ok": True, "approval": pending.to_dict()}

    @app.post("/api/ask")
    async def api_ask(body: AskRequest) -> JSONResponse:
        if _integrity_locked():
            return JSONResponse(
                status_code=423,
                content={"ok": False, "integrity_failed": True, "reply": "Sealed OS pack integrity check failed."},
            )
        if body.source == "voice" and voice_status["muted"]:
            return JSONResponse(status_code=409, content={"ok": False, "reply": "Voice microphone is muted."})
        rejection = prompt_rejection()
        if rejection:
            code, detail = rejection
            return JSONResponse(status_code=code, content={"ok": False, "detail": detail})

        res = await start_prompt(body.text, session_id=body.session_id, source=body.source)
        code = 423 if res.get("integrity_failed") else 200
        return JSONResponse(status_code=code, content=res)

    @app.post("/api/voice/tasks", status_code=202)
    async def submit_voice_task(body: VoiceTaskRequest) -> dict[str, Any]:
        if _integrity_locked():
            raise HTTPException(423, "Sealed OS pack integrity check failed.")
        if voice_status["muted"]:
            raise HTTPException(409, "Voice microphone is muted.")
        rejection = prompt_rejection(replace=body.replace_current)
        if rejection:
            raise HTTPException(*rejection)
        outstanding = sum(not task.done() for task in voice_tasks.values())
        if outstanding >= 4:
            raise HTTPException(409, "Vision is still stopping previous work.")
        if (agent.busy or any(not task.done() for task in pending_prompts)) and not body.replace_current:
            raise HTTPException(409, "A task is running. Say stop current task and then your new command.")
        if body.replace_current:
            agent.cancel()
        for old in list(voice_tasks):
            if len(voice_tasks) < 32:
                break
            if voice_tasks[old].done():
                del voice_tasks[old]
        task_id = uuid.uuid4().hex
        voice_tasks[task_id] = start_prompt(body.text, source="voice")
        return {"task_id": task_id, "state": "accepted"}

    @app.get("/api/voice/tasks/{task_id}")
    async def get_voice_task(task_id: str) -> dict[str, Any]:
        if _integrity_locked():
            raise HTTPException(423, "Sealed OS pack integrity check failed.")
        if voice_status["muted"]:
            raise HTTPException(409, "Voice microphone is muted.")
        task = voice_tasks.get(task_id)
        if task is None:
            raise HTTPException(404, "Voice task no longer available.")
        if not task.done():
            return {"state": "running"}
        try:
            result = task.result()
        except (Exception, asyncio.CancelledError):
            result = {"ok": False, "reply": "Task ended unexpectedly.", "task_status": "failed"}
        return {"state": "finished", "result": result}

    @app.post("/api/cancel")
    async def api_cancel() -> dict[str, Any]:
        agent.cancel()
        return {"ok": True}

    # --- Adaptive Learning Center API (strictly separated from audit_log & sealed pack) ---
    @app.get("/api/learning/status")
    async def api_learning_status() -> dict[str, Any]:
        return learning.get_metrics()

    @app.post("/api/learning/settings")
    async def api_learning_settings(body: LearningSettingsRequest) -> dict[str, Any]:
        updated = learning.update_settings(
            enabled=body.enabled,
            retention_days=body.retention_days,
            idle_learning=body.idle_learning,
        )
        return {"ok": True, "settings": updated}

    @app.get("/api/learning/preferences")
    async def api_learning_preferences(q: str = "") -> dict[str, Any]:
        return {"preferences": learning.search_preferences(q)}

    @app.delete("/api/learning/preferences/{key}")
    async def api_learning_delete_preference(key: str) -> dict[str, Any]:
        return {"ok": learning.delete_preference(key) > 0}

    @app.get("/api/learning/skills")
    async def api_learning_skills() -> dict[str, Any]:
        return {"skills": learning.list_skills()}

    @app.post("/api/learning/skills/{skill_id}/status")
    async def api_learning_skill_status(skill_id: str, body: SkillStatusRequest) -> dict[str, Any]:
        ok = learning.set_skill_status(skill_id, body.status)
        if not ok:
            raise HTTPException(status_code=404, detail="Skill not found or integrity verification failed.")
        memory.record_audit("learning_skill_status", {"skill_id": skill_id, "status": body.status}, decision=body.status)
        return {"ok": True}

    @app.post("/api/learning/skills/{skill_id}/rollback")
    async def api_learning_skill_rollback(skill_id: str) -> dict[str, Any]:
        if not learning.rollback_skill(skill_id):
            raise HTTPException(status_code=404, detail="Skill not found.")
        return {"ok": True}

    @app.delete("/api/learning/skills/{skill_id}")
    async def api_learning_skill_delete(skill_id: str) -> dict[str, Any]:
        if not learning.delete_skill(skill_id):
            raise HTTPException(status_code=404, detail="Skill not found.")
        return {"ok": True}

    @app.post("/api/learning/discover")
    async def api_learning_discover() -> dict[str, Any]:
        return {"created": learning.discover_skill_candidates(min_repeats=2)}

    @app.get("/api/learning/export")
    async def api_learning_export() -> dict[str, Any]:
        return learning.export_user_data()

    @app.post("/api/learning/wipe")
    async def api_learning_wipe() -> dict[str, Any]:
        counts = learning.wipe_user_data()
        memory.record_audit("learning_wiped", counts, decision="user_requested")
        return {"ok": True, "deleted": counts}

    @app.get("/api/agents")
    async def api_agents() -> dict[str, Any]:
        agents_list = [a.to_dict() for a in agent.specialists.refresh()]
        return {"count": len(agents_list), "agents": agents_list}

    @app.get("/api/voice/control")
    async def api_voice_control() -> dict[str, Any]:
        muted = bool(voice_status["muted"]) or _integrity_locked()
        return {"muted": muted, "playback_id": None if muted else voice_status["playback_id"]}

    @app.post("/api/voice/event")
    async def api_voice_event(body: VoiceEventRequest) -> dict[str, Any]:
        state = "muted" if voice_status["muted"] else body.state
        voice_status["state"] = state
        voice_status["playback_id"] = body.playback_id if state == "speaking" else None
        voice_status["message"] = None if voice_status["muted"] else body.message
        if body.audio_available is not None:
            voice_status["audio_available"] = body.audio_available
        elif body.state == "audio_unavailable":
            voice_status["audio_available"] = False
        await ws_manager.broadcast(
            {"type": "voice_state", "state": state, "playback_id": voice_status["playback_id"],
             "transcript": body.transcript,
             "message": voice_status["message"], "audio_available": voice_status["audio_available"],
             "muted": voice_status["muted"]}
        )
        # Voice capture/recognition is independent of the agent task lifecycle.
        # A wake scan must not reset an unrelated text request to idle.
        return {"ok": True}

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        if (not _local_transport(websocket.url.hostname, websocket.client.host if websocket.client else None)
                or not _origin_ok(websocket.headers.get("origin"), allowed_origins)):
            await websocket.close(code=1008)
            return
        if api_token and not _require_token_ok(websocket.query_params.get("token")):
            await websocket.close(code=1008)
            return

        session_id = websocket.query_params.get("session_id", "default")[:64]
        try:
            await ws_manager.connect(
                websocket, session_id=session_id, hello=lambda: {
                    "type": "hello",
                    "ask_receipts": True,
                    "receipt_notices": True,
                    "version": __version__,
                    "session_id": session_id,
                    "model_id": cfg.model.id,
                    "locked": True,
                    "integrity": integrity.to_dict(),
                    "voice": voice_status,
                    "hud_theme": cfg.hud.theme,
                    "pending_approvals": safety.list_pending(session_id=session_id),
                    "task_progress": progress.snapshot(session_id),
                },
            )
            while True:
                data = await websocket.receive_json()
                mtype = data.get("type")
                if mtype == "ask" and data.get("text"):
                    request_id = data.get("request_id")
                    correlated = (isinstance(request_id, str) and len(request_id) == 32
                                  and all(c in "0123456789abcdef" for c in request_id))

                    async def reject_ask(message: str) -> None:
                        if correlated:
                            await websocket.send_json({"type": "ask_ack", "request_id": request_id,
                                                       "accepted": False, "message": message})
                        else:
                            await websocket.send_json({"type": "error", "message": message})

                    if _integrity_locked():
                        await websocket.send_json({"type": "integrity_alert", "report": integrity.to_dict()})
                        if correlated:
                            await reject_ask("Vision execution is locked.")
                        continue
                    if data.get("source") == "voice" and voice_status["muted"]:
                        await reject_ask("Voice microphone is muted.")
                        continue
                    rejection = prompt_rejection()
                    if rejection:
                        await reject_ask(rejection[1])
                        continue
                    start_prompt(str(data["text"])[:4000], session_id=session_id,
                                 source=str(data.get("source", "text")))
                    if correlated:
                        # Admission only, never execution success. Send only to
                        # the originating socket, not other HUDs in its session.
                        await websocket.send_json({"type": "ask_ack", "request_id": request_id,
                                                   "accepted": True})
                elif mtype == "approval":
                    if _integrity_locked():
                        continue
                    safety.resolve_approval(
                        str(data.get("approval_id", "")),
                        bool(data.get("approved", False)),
                        session_id=session_id,
                        source="hud",
                    )
                elif mtype == "dismiss_receipt_warning":
                    # Local acknowledgement is not action approval, retry,
                    # or cancellation. Match exactly the current session/id.
                    notice_id = data.get("id")
                    if progress.dismiss_receipt_warning(session_id, notice_id):
                        await ws_manager.broadcast({
                            "type": "receipt_warning_dismissed", "id": notice_id,
                            "session_id": session_id,
                        }, session_id=session_id)
                elif mtype == "cancel":
                    agent.cancel()
                elif mtype == "stop_speech":
                    # Playback belongs to the shared local speaker, not the active
                    # agent task. An old frame must never silence the next utterance.
                    current = voice_status["playback_id"]
                    if current is not None and data.get("playback_id") == current:
                        voice_status["playback_id"] = None
                        # Do not report idle until the voice process acknowledges it.
                elif mtype == "voice_mute":
                    requested = data.get("muted")
                    if not isinstance(requested, bool):
                        continue
                    try:
                        if requested:
                            # Create without following an existing symbolic link.
                            try:
                                mute_marker.touch(mode=0o600, exist_ok=False)
                            except FileExistsError:
                                pass
                        else:
                            mute_marker.unlink(missing_ok=True)
                        voice_status["muted"] = requested
                    except OSError:
                        # Fail closed even if persistence is unavailable.
                        voice_status["muted"] = True
                        await websocket.send_json({"type": "error", "message": "Could not persist microphone privacy setting."})
                    voice_status["playback_id"] = None
                    voice_status["state"] = "muted" if voice_status["muted"] else "idle"
                    voice_status["message"] = None
                    await ws_manager.broadcast(
                        {"type": "voice_state", "state": voice_status["state"], "muted": voice_status["muted"],
                         "audio_available": voice_status["audio_available"]}
                    )
        except WebSocketDisconnect:
            ws_manager.disconnect(websocket)
            safety.cancel_session_approvals(session_id)
        except Exception:
            ws_manager.disconnect(websocket)
            safety.cancel_session_approvals(session_id)

    @app.websocket("/ws/terminal")
    async def ws_terminal(websocket: WebSocket) -> None:
        if (not _local_transport(websocket.url.hostname, websocket.client.host if websocket.client else None)
                or not _origin_ok(websocket.headers.get("origin"), allowed_origins)):
            await websocket.close(code=1008)
            return
        if api_token and not _require_token_ok(websocket.query_params.get("token")):
            await websocket.close(code=1008)
            return
        if _integrity_locked():
            await websocket.close(code=1008)
            return
        await handle_terminal_ws(websocket)

    # Serve compiled React HUD bundle using strict `is_relative_to()` guard.
    dist = cfg.hud_dist_dir
    if dist.is_dir() and (dist / "index.html").is_file():
        dist_resolved = dist.resolve()
        assets = dist / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="hud-assets")

        @app.get("/{full_path:path}")
        async def serve_hud(full_path: str) -> FileResponse:
            lower = full_path.lstrip("/").lower()
            if lower in {"docs", "redoc", "openapi.json"} or lower.startswith(("api/", "docs/", "redoc/")):
                raise HTTPException(status_code=404, detail="Not found")
            if full_path:
                target = (dist_resolved / full_path).resolve()
                if target.is_relative_to(dist_resolved) and target.is_file():
                    return FileResponse(str(target))
            return FileResponse(str(dist_resolved / "index.html"))

    return app


def run_server() -> None:
    cfg = load_config()
    uvicorn.run(
        create_app(cfg),
        host=cfg.hud.daemon_host,
        port=cfg.hud.daemon_port,
        log_level="info",
    )
