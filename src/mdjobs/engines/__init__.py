"""Engine adapters. `get_adapter(name, machine)` returns the adapter for a capability/engine name."""

from __future__ import annotations

from typing import Any

from ..core.errors import ConfigError
from .base import EngineAdapter

_ADAPTERS: dict[str, str] = {
    "amber": "mdjobs.engines.amber:AmberAdapter",
    "gromacs": "mdjobs.engines.gromacs:GromacsAdapter",
    "mock": "mdjobs.engines.mock:MockAdapter",
}


def adapter_names() -> list[str]:
    return sorted(_ADAPTERS)


def base_engine(capability: str) -> str:
    """'gromacs_plumed' is a capability of the gromacs adapter."""
    return capability.split("_", 1)[0] if capability.startswith("gromacs") else capability


def get_adapter(name: str, machine: Any) -> EngineAdapter:
    import importlib

    key = base_engine(name)
    if key not in _ADAPTERS:
        raise ConfigError(f"no engine adapter named '{name}' (available: {', '.join(adapter_names())})")
    mod, cls = _ADAPTERS[key].split(":")
    return getattr(importlib.import_module(mod), cls)(machine)
