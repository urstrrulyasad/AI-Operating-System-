"""Lightweight asyncio reminder & notification scheduler with logging."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from .memory import VisionMemory

logger = logging.getLogger("vision.scheduler")
NotifyCallback = Callable[[dict[str, Any]], Awaitable[None]]


class VisionScheduler:
    def __init__(
        self,
        memory: VisionMemory,
        on_reminder: NotifyCallback,
        poll_seconds: float = 2.0,
        *,
        on_idle_learning: Callable[[], Awaitable[None]] | None = None,
        learning_interval_seconds: float = 300.0,
    ) -> None:
        self.memory = memory
        self.on_reminder = on_reminder
        self.poll_seconds = poll_seconds
        self.on_idle_learning = on_idle_learning
        self.learning_interval_seconds = learning_interval_seconds
        self._last_learning_ts = 0.0
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._loop(), name="vision-scheduler")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                due = self.memory.pop_due_reminders()
                for rem in due:
                    self.memory.record_audit(
                        "reminder_fired", rem, tool_name="scheduler", risk_tier="safe", decision="auto"
                    )
                    await self.on_reminder(rem)
                if self.on_idle_learning is not None:
                    now_ts = asyncio.get_running_loop().time()
                    if now_ts - self._last_learning_ts >= self.learning_interval_seconds:
                        self._last_learning_ts = now_ts
                        await self.on_idle_learning()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Scheduler tick failed: %s", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                continue
