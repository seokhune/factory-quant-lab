"""Context, service registry, typed event bus and undoable registrations.

Inspired by the "everything is a plugin" idea of DeepSeek Harness / Cordis
(both MIT). This is an independent, much smaller Python implementation.

* ``ctx.provide(name, impl)``   -> claims a service key, returns a disposer
* ``ctx.get(name)``             -> looks a service up (raises ServiceMissing)
* ``ctx.register(kind, name, obj)`` -> adds to a named registry (strategy,
  data, metric, gate, ...), returns a disposer
* ``ctx.on(event, handler)`` / ``ctx.emit(event, **payload)`` -> typed events

Every registration made while a plugin's ``apply(ctx, config)`` runs is
recorded against that plugin, so ``ctx.unmount(name)`` unwinds all of it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

Disposer = Callable[[], None]


class ServiceMissing(LookupError):
    pass


class UnknownEvent(KeyError):
    pass


# Built-in event names and the payload keys each one must carry.
EVENTS: Dict[str, tuple] = {
    "plugin.mounted": ("name",),
    "plugin.unmounted": ("name",),
    "hypothesis.drafted": ("hypothesis_id", "path"),
    "hypothesis.sealed": ("hypothesis_id", "phase", "seal_hash"),
    "run.started": ("hypothesis_id", "phase"),
    "run.finished": ("hypothesis_id", "phase", "result_path"),
    "gate.checked": ("hypothesis_id", "phase", "gate", "status"),
    "verdict.decided": ("hypothesis_id", "phase", "verdict"),
    "report.written": ("hypothesis_id", "path"),
    "dashboard.written": ("path",),
    "audit.finished": ("ok",),
}


@dataclass
class _Mounted:
    name: str
    disposers: List[Disposer] = field(default_factory=list)
    config: dict = field(default_factory=dict)


class EventBus:
    def __init__(self) -> None:
        self._handlers: Dict[str, List[Callable[..., Any]]] = defaultdict(list)
        self._events: Dict[str, tuple] = dict(EVENTS)

    def declare(self, name: str, required: tuple = ()) -> Disposer:
        if name in self._events:
            raise ValueError(f"event already declared: {name}")
        self._events[name] = tuple(required)
        return lambda: self._events.pop(name, None)

    def on(self, name: str, handler: Callable[..., Any]) -> Disposer:
        if name not in self._events:
            raise UnknownEvent(name)
        self._handlers[name].append(handler)

        def dispose() -> None:
            if handler in self._handlers[name]:
                self._handlers[name].remove(handler)

        return dispose

    def emit(self, _event: str, /, **payload: Any) -> None:
        if _event not in self._events:
            raise UnknownEvent(_event)
        missing = [k for k in self._events[_event] if k not in payload]
        if missing:
            raise TypeError(f"event {_event} missing payload keys: {missing}")
        for handler in list(self._handlers[_event]):
            handler(**payload)


class Context:
    def __init__(self, root: Any = None, config: Optional[dict] = None) -> None:
        self.root = root
        self.config = config or {}
        self.bus = EventBus()
        self._services: Dict[str, Any] = {}
        self._registries: Dict[str, Dict[str, Any]] = defaultdict(dict)
        self._mounted: Dict[str, _Mounted] = {}
        self._current: Optional[_Mounted] = None

    # -- bookkeeping -----------------------------------------------------
    def _track(self, disposer: Disposer) -> Disposer:
        if self._current is not None:
            self._current.disposers.append(disposer)
        return disposer

    # -- services --------------------------------------------------------
    def provide(self, name: str, impl: Any, replace: bool = False) -> Disposer:
        if name in self._services and not replace:
            raise ValueError(
                f"service '{name}' is already provided; unmount its plugin or pass replace=True"
            )
        previous = self._services.get(name)
        self._services[name] = impl

        def dispose() -> None:
            if self._services.get(name) is impl:
                if previous is not None:
                    self._services[name] = previous
                else:
                    self._services.pop(name, None)

        return self._track(dispose)

    def get(self, name: str) -> Any:
        try:
            return self._services[name]
        except KeyError:
            raise ServiceMissing(
                f"no plugin provides service '{name}'. Check the plugins list in lab.yaml."
            ) from None

    def has(self, name: str) -> bool:
        return name in self._services

    # -- registries ------------------------------------------------------
    def register(self, kind: str, name: str, obj: Any) -> Disposer:
        reg = self._registries[kind]
        if name in reg:
            raise ValueError(f"{kind} '{name}' is already registered")
        reg[name] = obj

        def dispose() -> None:
            if reg.get(name) is obj:
                reg.pop(name, None)

        return self._track(dispose)

    def registry(self, kind: str) -> Dict[str, Any]:
        return dict(self._registries[kind])

    def lookup(self, kind: str, name: str) -> Any:
        try:
            return self._registries[kind][name]
        except KeyError:
            known = ", ".join(sorted(self._registries[kind])) or "none"
            raise ServiceMissing(f"unknown {kind} '{name}' (registered: {known})") from None

    # -- events ----------------------------------------------------------
    def on(self, name: str, handler: Callable[..., Any]) -> Disposer:
        return self._track(self.bus.on(name, handler))

    def declare_event(self, name: str, required: tuple = ()) -> Disposer:
        return self._track(self.bus.declare(name, required))

    def emit(self, _event: str, /, **payload: Any) -> None:
        self.bus.emit(_event, **payload)

    # -- plugins ---------------------------------------------------------
    def mount(self, name: str, plugin: Any, config: Optional[dict] = None) -> None:
        if name in self._mounted:
            raise ValueError(f"plugin '{name}' is already mounted")
        apply = getattr(plugin, "apply", None)
        if apply is None:
            raise TypeError(f"plugin '{name}' has no apply(ctx, config)")
        rec = _Mounted(name=name, config=dict(config or {}))
        self._current = rec
        try:
            extra = apply(self, rec.config)
        except Exception:
            self._current = None
            for d in rec.disposers[::-1]:
                d()
            raise
        self._current = None
        if callable(extra):
            rec.disposers.append(extra)
        elif isinstance(extra, (list, tuple)):
            rec.disposers.extend(d for d in extra if callable(d))
        self._mounted[name] = rec
        self.emit("plugin.mounted", name=name)

    def unmount(self, name: str) -> None:
        rec = self._mounted.pop(name)
        for d in rec.disposers[::-1]:
            d()
        self.emit("plugin.unmounted", name=name)

    @property
    def mounted(self) -> List[str]:
        return list(self._mounted)

    def is_mounted(self, name: str) -> bool:
        return name in self._mounted
