"""Decorator-based tool registry & catalog exporter."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from ..config import VisionConfig
from ..integrity import IntegrityReport
from ..memory import VisionMemory


@dataclass
class ToolContext:
    config: VisionConfig
    memory: VisionMemory
    integrity: IntegrityReport


ToolHandler = Callable[[dict[str, Any], ToolContext], Awaitable[dict[str, Any]] | dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler

    def to_prompt_line(self) -> str:
        props = self.parameters.get("properties", {})
        required = set(self.parameters.get("required", []))
        args = []
        for k, v in props.items():
            mark = "*" if k in required else ""
            kind = v.get("type", "any")
            # Exact schema-level enumerations and numerical bounds, derived
            # from the registry (not a stale, separately maintained 33-tool list).
            if "enum" in v:
                kind += "[" + "|".join(str(x) for x in v["enum"]) + "]"
            elif "minimum" in v or "maximum" in v:
                kind += f"[{v.get('minimum', '')}..{v.get('maximum', '')}]"
            args.append(f"{k}{mark}:{kind}")
        return f"- {self.name}({', '.join(args)}): {self.description}"


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(
        self,
        name: str,
        description: str,
        parameters: dict[str, Any],
        handler: ToolHandler,
    ) -> None:
        if name in self._tools:
            raise ValueError(f"Duplicate tool registration: {name}")
        self._tools[name] = ToolSpec(
            name=name,
            description=description,
            parameters=parameters,
            handler=handler,
        )

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools.keys())

    def prompt_catalog(self) -> str:
        return "\n".join(self._tools[n].to_prompt_line() for n in self.names())

    def export_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            }
            for spec in (self._tools[n] for n in self.names())
        ]

    async def execute(self, name: str, arguments: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        spec = self._tools.get(name)
        if spec is None:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        result = spec.handler(arguments or {}, ctx)
        if inspect.isawaitable(result):
            return await result
        return result
