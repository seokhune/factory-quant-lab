"""Resolve and mount plugins listed in lab.yaml.

Resolution order for a plugin entry ``kind.name``:
  1. built-in module  ``qlab.strategies.<name>`` (kind == strategy) or ``qlab.plugins.<kind>_<name>``
  2. a file in the lab: ``strategies/<name>.py`` or ``plugins/<kind>_<name>.py``
  3. an installed entry point in group ``qlab.plugins`` with that exact name
Entries may also be ``{path: plugins/foo.py}`` or ``{name: x, config: {...}}``.
"""
from __future__ import annotations

import importlib
import importlib.util
import sys
from importlib import metadata
from pathlib import Path
from types import ModuleType
from typing import Any, Dict, List, Optional, Tuple

from .context import Context
from .lab import Lab

ENTRY_POINT_GROUP = "qlab.plugins"


def entry_points() -> Dict[str, Any]:
    try:
        eps = metadata.entry_points(group=ENTRY_POINT_GROUP)
    except TypeError:  # pragma: no cover - very old importlib.metadata
        eps = metadata.entry_points().get(ENTRY_POINT_GROUP, [])
    return {ep.name: ep for ep in eps}


def _load_file(path: Path) -> ModuleType:
    mod_name = f"qlab_local_{path.stem}_{abs(hash(str(path)))}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load plugin file {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


def _ensure_apply(obj: Any) -> Any:
    """Allow a strategy file with only @strategy-decorated classes to act as a plugin."""
    if hasattr(obj, "apply"):
        return obj
    classes = getattr(obj, "__qlab_strategies__", None)
    if classes:
        from qlab.strategies.base import as_plugin
        obj.apply = as_plugin(*classes)
        return obj
    raise TypeError(f"{obj!r} is not a plugin (no apply(ctx, config))")


def resolve(name: str, lab: Optional[Lab] = None) -> Any:
    if "." in name:
        kind, short = name.split(".", 1)
        module_name = f"qlab.strategies.{short}" if kind == "strategy" else f"qlab.plugins.{kind}_{short}"
    else:
        kind, short = name, name
        module_name = f"qlab.plugins.{name}"
    try:
        return _ensure_apply(importlib.import_module(module_name))
    except ModuleNotFoundError as exc:
        if exc.name != module_name:
            raise
    if lab is not None:
        cands = [lab.root / "strategies" / f"{short}.py"] if kind == "strategy" else []
        cands.append(lab.root / "plugins" / f"{kind}_{short}.py")
        cands.append(lab.root / "plugins" / f"{name}.py")
        for c in cands:
            if c.is_file():
                return _ensure_apply(_load_file(c))
    eps = entry_points()
    if name in eps:
        return _ensure_apply(eps[name].load())
    raise ModuleNotFoundError(f"plugin '{name}' not found (built-in, lab file, or entry point)")


def _entries(lab: Lab) -> List[Tuple[str, Any, dict]]:
    out = []
    plugin_cfg = lab.config.get("config") or {}
    for item in lab.config.get("plugins") or []:
        if isinstance(item, str):
            out.append((item, None, plugin_cfg.get(item, {})))
        elif isinstance(item, dict) and "path" in item:
            p = lab.resolve(item["path"])
            key = item.get("name") or f"path:{Path(item['path']).as_posix()}"
            out.append((key, p, item.get("config") or plugin_cfg.get(key, {})))
        elif isinstance(item, dict) and "name" in item:
            if item.get("enabled", True) is False:
                continue
            out.append((item["name"], None, item.get("config") or plugin_cfg.get(item["name"], {})))
    if lab.config.get("discover_entry_points"):
        listed = {n for n, _, _ in out}
        for n in entry_points():
            if n not in listed:
                out.append((n, None, plugin_cfg.get(n, {})))
    return out


def build_context(lab: Lab) -> Context:
    ctx = Context(root=lab.root, config=lab.config)
    ctx.lab = lab  # type: ignore[attr-defined]
    for name, path, cfg in _entries(lab):
        plugin = _ensure_apply(_load_file(path)) if path is not None else resolve(name, lab)
        ctx.mount(name, plugin, cfg)
    return ctx
