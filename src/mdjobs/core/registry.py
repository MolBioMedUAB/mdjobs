"""Method registry: name -> MethodPlugin, discovered from src/mdjobs/methods/* (CLAUDE.md §3).

Every method package exposes `PLUGIN` (a MethodPlugin subclass or instance) in its __init__.py. The package folder name
must equal PLUGIN.name. Folders starting with '_' (the template) are private: hidden from `mdjobs methods`, but registered,
so the conformance suite covers them.
"""

from __future__ import annotations

import importlib
import importlib.util
import pkgutil
import sys
from pathlib import Path
from typing import Annotated, Any, Iterable, Literal, Union

from pydantic import Field, TypeAdapter, create_model

from .config import JobBase
from .errors import ConfigError, RegistryError
from .plugin import MethodPlugin

_plugins: dict[str, MethodPlugin] = {}
_models: dict[str, type] = {}
_discovered = False
_loaded_dirs: set[Path] = set()


def reset() -> None:
    """Forget everything (tests)."""
    global _discovered
    _plugins.clear()
    _models.clear()
    _loaded_dirs.clear()
    _discovered = False
    for k in [k for k in sys.modules if k.startswith("mdjobs.methods.") and k.count(".") == 2]:
        del sys.modules[k]


def _register(module_name: str, folder_name: str, module: Any) -> None:
    if not hasattr(module, "PLUGIN"):
        raise RegistryError(f"method package '{folder_name}' does not define PLUGIN in its __init__.py")
    plug = module.PLUGIN
    plug = plug() if isinstance(plug, type) else plug
    if not isinstance(plug, MethodPlugin):
        raise RegistryError(f"method package '{folder_name}': PLUGIN must be a MethodPlugin subclass")
    for attr in ("name", "engines", "config_model", "version"):
        if not hasattr(plug, attr):
            raise RegistryError(f"method '{folder_name}': PLUGIN lacks the class attribute '{attr}'")
    if plug.name != folder_name:
        raise RegistryError(f"method folder '{folder_name}' declares name '{plug.name}': they must be equal")
    if plug.name in _plugins:
        raise RegistryError(f"method '{plug.name}' is registered twice")
    _plugins[plug.name] = plug


def discover(extra: Iterable[str | Path] = ()) -> dict[str, MethodPlugin]:
    """Import every package under mdjobs.methods (once), plus the method folders found in `extra` directories (tests)."""
    global _discovered
    if not _discovered:
        import mdjobs.methods as pkg

        for info in pkgutil.iter_modules(pkg.__path__):
            if info.ispkg:
                _register(
                    f"mdjobs.methods.{info.name}", info.name, importlib.import_module(f"mdjobs.methods.{info.name}")
                )
        _discovered = True
    for d in extra:
        d = Path(d)
        for sub in sorted(p for p in d.iterdir() if (p / "__init__.py").is_file()):
            if sub.resolve() in _loaded_dirs:  # already registered from this directory (discover may be called again)
                continue
            _loaded_dirs.add(sub.resolve())
            modname = f"mdjobs.methods.{sub.name}"
            spec = importlib.util.spec_from_file_location(
                modname, sub / "__init__.py", submodule_search_locations=[str(sub)]
            )
            mod = importlib.util.module_from_spec(spec)
            sys.modules[modname] = mod
            spec.loader.exec_module(mod)
            _register(modname, sub.name, mod)
    _models.clear()
    return _plugins


def _ensure() -> None:
    if not _discovered:
        discover()


def names(include_private: bool = False) -> list[str]:
    _ensure()
    return sorted(n for n, p in _plugins.items() if include_private or not p.private)


def get(name: str) -> MethodPlugin:
    _ensure()
    if name not in _plugins:
        raise ConfigError(f"unknown method '{name}'. Registered methods: {', '.join(names()) or '(none)'}")
    return _plugins[name]


def all_plugins(include_private: bool = True) -> list[MethodPlugin]:
    _ensure()
    return [_plugins[n] for n in names(include_private)]


def job_model(name: str) -> type[JobBase]:
    """JobBase + the method's config_model, with `method` fixed to the method name."""
    plug = get(name)
    if name not in _models:
        _models[name] = create_model(
            f"Job_{name.strip('_')}",
            __base__=(JobBase, plug.config_model),
            method=(Literal[name], ...),  # type: ignore[valid-type]
        )
    return _models[name]


def job_adapter() -> TypeAdapter:
    """Discriminated union over `method` of every registered job model (schema generation, documentation)."""
    variants = [job_model(n) for n in names(include_private=True)]
    if not variants:
        raise RegistryError("no methods registered")
    union = variants[0] if len(variants) == 1 else Annotated[Union[tuple(variants)], Field(discriminator="method")]
    return TypeAdapter(union)
