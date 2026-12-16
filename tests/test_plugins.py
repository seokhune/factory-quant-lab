import types

import pytest
import yaml

from qlab.core import Context, ServiceMissing
from qlab.core.context import UnknownEvent
from qlab.core.lab import Lab
from qlab.core.loader import build_context
from qlab.core.summary import lab_summary

from conftest import make


def test_registrations_are_undoable():
    ctx = Context()
    seen = []
    plugin = types.SimpleNamespace(apply=lambda c, cfg: (
        c.provide("svc", object()), c.register("metric", "m", len),
        c.on("run.started", lambda **k: seen.append(k)), c.declare_event("x.custom", ("a",))))
    ctx.mount("p", plugin)
    assert ctx.has("svc") and "m" in ctx.registry("metric")
    ctx.emit("run.started", hypothesis_id="h", phase="insample")
    ctx.emit("x.custom", a=1)
    assert len(seen) == 1
    ctx.unmount("p")
    assert not ctx.has("svc") and "m" not in ctx.registry("metric")
    ctx.emit("run.started", hypothesis_id="h", phase="insample")
    assert len(seen) == 1
    with pytest.raises(UnknownEvent):
        ctx.emit("x.custom", a=1)
    with pytest.raises(ServiceMissing):
        ctx.get("svc")


def test_failed_apply_rolls_back():
    ctx = Context()

    def bad(c, cfg):
        c.provide("half", 1)
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        ctx.mount("bad", types.SimpleNamespace(apply=bad))
    assert not ctx.has("half") and not ctx.is_mounted("bad")


def test_typed_events_require_payload():
    ctx = Context()
    with pytest.raises(TypeError):
        ctx.emit("verdict.decided", hypothesis_id="x")


def _set_plugins(lab_dir, transform):
    cfg = yaml.safe_load((lab_dir / "lab.yaml").read_text())
    cfg["plugins"] = transform(cfg["plugins"])
    (lab_dir / "lab.yaml").write_text(yaml.safe_dump(cfg))


def test_disabling_a_required_gate_makes_run_error(lab_dir):
    _set_plugins(lab_dir, lambda ps: [p for p in ps if p != "gate.dsr_holm"])
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal("btc-sma-50-200")
    out = p.run("btc-sma-50-200")
    assert out["verdict"] == "ERROR"
    assert any(g["gate"] == "core.required_gates" and g["status"] == "ERROR" for g in out["gates"])
    assert lab_summary(lab)["hypotheses"][0]["corrected"] == "ERROR"


def test_drop_in_strategy_file(lab_dir):
    (lab_dir / "strategies" / "always_long.py").write_text(
        "from qlab.strategies.base import Strategy, strategy\n\n"
        "@strategy('always_long')\n"
        "class AlwaysLong(Strategy):\n"
        "    defaults = {}\n"
        "    def target_weights(self, bars):\n"
        "        return bars.close.notna().astype(float)\n")
    _set_plugins(lab_dir, lambda ps: ps + ["strategy.always_long"])
    lab, ctx = make(lab_dir)
    assert "always_long" in ctx.registry("strategy")


def test_path_plugin_and_custom_gate(lab_dir):
    (lab_dir / "plugins" / "gate_strict.py").write_text(
        "from qlab.core.types import FAIL, Gate, GateResult\n"
        "class Strict(Gate):\n"
        "    name = 'strict'\n"
        "    def after_run(self, ctx, run, result):\n"
        "        return GateResult('strict', FAIL, 'always fails')\n"
        "def apply(ctx, config):\n"
        "    ctx.register('gate', 'strict', Strict())\n")
    _set_plugins(lab_dir, lambda ps: ps + [{"path": "plugins/gate_strict.py"}])
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal("btc-sma-50-200")
    assert p.run("btc-sma-50-200")["verdict"] in ("FAIL", "ERROR")


def test_pipeline_is_replaceable(lab_dir):
    (lab_dir / "plugins" / "pipeline_mine.py").write_text(
        "class P:\n"
        "    def seal(self, hid, phase='insample'):\n"
        "        return {'seal_hash': 'x'}\n"
        "def apply(ctx, config):\n"
        "    ctx.provide('pipeline', P())\n")
    _set_plugins(lab_dir, lambda ps: [p for p in ps if p != "pipeline.default"] + ["pipeline.mine"])
    lab, ctx = make(lab_dir)
    assert ctx.get("pipeline").seal("anything") == {"seal_hash": "x"}


def test_entry_point_discovery(lab_dir, monkeypatch):
    import qlab.core.loader as loader
    mod = types.SimpleNamespace(apply=lambda c, cfg: c.register("metric", "ep_metric", len))
    ep = types.SimpleNamespace(name="ext", load=lambda: mod)
    monkeypatch.setattr(loader, "entry_points", lambda: {"ext": ep})
    _set_plugins(lab_dir, lambda ps: ps + ["ext"])
    lab, ctx = make(lab_dir)
    assert "ep_metric" in ctx.registry("metric")
