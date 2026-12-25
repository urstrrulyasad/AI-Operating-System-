"""Built-in Vision OS tools (no model-swap or policy-edit tools exist)."""

from .registry import ToolContext, ToolRegistry
from . import apps, clipboard, files, gui, memory_tools, scheduler_tools, shell, system


def build_default_registry() -> ToolRegistry:
    reg = ToolRegistry()
    system.register(reg)
    files.register(reg)
    apps.register(reg)
    shell.register(reg)
    scheduler_tools.register(reg)
    memory_tools.register(reg)
    clipboard.register(reg)
    gui.register(reg)
    return reg


__all__ = ["ToolContext", "ToolRegistry", "build_default_registry"]
