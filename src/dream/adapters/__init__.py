"""Source adapters. Each adapter module has a module attribute ADAPTER.

The list below is fixed. A module that does not exist yet is reported, not hidden:
the caller shows it with coverage "unavailable" and the reason "adapter not implemented".
"""
from __future__ import annotations

import importlib

ADAPTER_MODULES = (
    "repository_memory",
    "git_history",
    "documents",
    "claude_code",
    "codex",
    "copilot",
    "earlier_dreams",
    "imported",
)


def load_adapters() -> tuple[dict[str, object], list[str]]:
    """Return (adapters by module name, names of the modules that are not implemented)."""
    found: dict[str, object] = {}
    missing: list[str] = []
    for name in ADAPTER_MODULES:
        try:
            module = importlib.import_module(f"{__name__}.{name}")
        except ModuleNotFoundError as error:
            if error.name != f"{__name__}.{name}":
                raise
            missing.append(name)
            continue
        found[name] = module.ADAPTER
    return found, missing
