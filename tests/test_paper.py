"""Paper trading (simulation only): eligibility, seal lock, idempotent steps, ledger, drift."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from qlab.core import integrity
from qlab.core import paper as pcore
from qlab.plugins.paper_engine import drift_stats
from conftest import REPO, force_writable, make

BTC = "btc-sma-50-200"


def _btc_pass_spec(lab_dir):
    """The bundled BTC example with criteria loose enough to PASS (a test fixture, not a result)."""
    spec = yaml.safe_load((lab_dir / "examples" / "btc-sma-50-200.yaml").read_text())
    spec["pass_criteria"] = [{"metric": "n_obs", "op": ">=", "value": 10}]
    (lab_dir / "hypotheses" / f"{BTC}.yaml").write_text(yaml.safe_dump(spec))
    cfg = yaml.safe_load((lab_dir / "lab.yaml").read_text())
    cfg["lab"]["dsr_threshold"] = 0.0     # fixture: make the corrected verdict reachable
    cfg["lab"]["alpha"] = 1.0
    (lab_dir / "lab.yaml").write_text(yaml.safe_dump(cfg))


def _run(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal(BTC)
    p.run(BTC)
    return lab, ctx


def test_refuses_unsealed_and_unrun(lab_dir):
    lab, ctx = make(lab_dir)
    eng = ctx.get("paper_engine")
    with pytest.raises(pcore.PaperError, match="not sealed"):
        eng.start(BTC)
    ctx.get("pipeline").seal(BTC)
    with pytest.raises(pcore.PaperError, match="no recorded in-sample run"):
        eng.start(BTC, exploratory=True)


def test_refuses_fail_unless_exploratory(lab_dir):
    spec = yaml.safe_load((lab_dir / "examples" / "btc-sma-50-200.yaml").read_text())
    spec["pass_criteria"] = [{"metric": "sharpe", "op": ">=", "value": 99}]   # guaranteed FAIL
    (lab_dir / "hypotheses" / f"{BTC}.yaml").write_text(yaml.safe_dump(spec))
    lab, ctx = _run(lab_dir)
    eng = ctx.get("paper_engine")
    with pytest.raises(pcore.PaperError, match="not PASS"):
        eng.start(BTC)
    out = eng.start(BTC, exploratory=True)
    assert out["label"] == "exploratory" and out["mode"] == "live"


def test_live_step_is_forward_only_and_idempotent(lab_dir):
    _btc_pass_spec(lab_dir)
    lab, ctx = _run(lab_dir)
    eng = ctx.get("paper_engine")
    out = eng.start(BTC)
    assert out["label"] == "validated"
    n0 = len(pcore.paper_ledger(lab).entries())
    s1 = eng.step(BTC)              # stored data has no bar after the start: nothing to do
    s2 = eng.step(BTC)
    assert s1["skipped"] and s2["skipped"]
    assert len(pcore.paper_ledger(lab).entries()) == n0
    assert integrity.verify_lab(lab)["ok"]


def _replay_lab(lab_dir):
    _btc_pass_spec(lab_dir)
    lab, ctx = _run(lab_dir)
    p = ctx.get("pipeline")
    eng = ctx.get("paper_engine")
    with pytest.raises(pcore.PaperError, match="holdout phase sealed and run"):
        eng.start(BTC, replay_from="2026-11-01")
    with pytest.raises(pcore.PaperError, match="before the holdout boundary"):
        eng.start(BTC, replay_from="2023-06-01")
    p.seal(BTC, "holdout")
    p.run(BTC, "holdout")
    return lab, ctx, eng


def test_replay_steps_idempotent_per_bar_and_drift_zero(lab_dir):
    lab, ctx, eng = _replay_lab(lab_dir)
    eng.start(BTC, replay_from="2026-11-01")
    a = eng.step(BTC, until="2026-11-05")
    assert len(a["new_bars"]) == 5
    n = len(pcore.paper_ledger(lab).entries())
    b = eng.step(BTC, until="2026-11-05")           # same bars again -> nothing written
    assert b["skipped"] and len(pcore.paper_ledger(lab).entries()) == n
    c = eng.step(BTC)                                # replay default: exactly one more bar
    assert c["new_bars"] == ["2026-11-06 00:00:00+00:00"]
    sess = pcore.active_session(lab, BTC)
    d = eng.drift(sess)
    st = d["stats"]
    assert st["n_bars"] == 6
    assert st["tracking_error"] == pytest.approx(0.0, abs=1e-12)     # paper == shadow backtest
    assert all(f["simulated"] for e in sess["steps"] for f in e["payload"]["fills"])
    assert integrity.verify_lab(lab)["ok"]
    out = ctx.get("paper_reporter").write(BTC)
    html = Path(out).read_text(encoding="utf-8")
    assert "no real orders" in html and "Tracking error" in html
    dash = ctx.get("dashboard").write().read_text(encoding="utf-8")
    assert "Paper trading" in dash and "Exploratory or replay" in dash and BTC in dash
    eng.stop(BTC, "test")
    with pytest.raises(pcore.PaperError):
        eng.step(BTC)


def test_seal_lock_enforced(lab_dir):
    lab, ctx, eng = _replay_lab(lab_dir)
    eng.start(BTC, replay_from="2026-11-01")
    eng.step(BTC)
    sealed = lab.sealed_path(BTC, "insample")
    force_writable(sealed)
    doc = json.loads(sealed.read_text())
    doc["spec"]["strategy"]["params"]["fast"] = 10          # try to change params under the seal
    sealed.write_text(json.dumps(doc))
    with pytest.raises(integrity.IntegrityError):
        eng.step(BTC)
    assert not integrity.verify_lab(lab)["ok"]


def test_paper_ledger_tamper_detected(lab_dir):
    lab, ctx, eng = _replay_lab(lab_dir)
    eng.start(BTC, replay_from="2026-11-01")
    eng.step(BTC, until="2026-11-03")
    path = lab.root / "paper" / "ledger.jsonl"
    lines = path.read_text().splitlines()
    e = json.loads(lines[2])
    e["payload"]["nav"] = 2.0                                 # inflate simulated PnL
    lines[2] = json.dumps(e, sort_keys=True)
    path.write_text("\n".join(lines) + "\n")
    chk = integrity.verify_lab(lab)
    assert not chk["ok"] and any("paper ledger" in p for p in chk["problems"])
    with pytest.raises(integrity.IntegrityError):
        eng.step(BTC)                                         # refuses to append to a broken chain


def test_drift_stats():
    idx = pd.bdate_range("2026-01-01", periods=5)
    paper = pd.Series([0.01, -0.02, 0.0, 0.01, np.nan], index=idx)
    shadow = pd.Series([0.01, -0.01, 0.0, 0.01, 0.0], index=idx)
    st = drift_stats(paper, shadow, 252, {"sharpe": 1.0, "max_drawdown": -0.1})
    d = (paper - shadow).dropna()
    assert st["tracking_error"] == pytest.approx(d.std(ddof=1) * np.sqrt(252))
    assert st["n_bars"] == 5 and st["n_valid"] == 4                  # missing return stays missing
    assert st["max_drawdown"] == pytest.approx(-0.02, abs=1e-12)
    assert st["sharpe_gap"] == pytest.approx(st["sharpe_so_far"] - 1.0)
    empty = drift_stats(pd.Series(dtype=float), None, 252, {})
    assert empty["sharpe_so_far"] is None and empty["tracking_error"] is None


def test_no_broker_or_order_code_present():
    pat = re.compile(r"create_order|place_order|submit_order|cancel_order|alpaca|ib_insync|ibapi|"
                     r"apiKey|api_key|api_secret|secret_key|private_key|/api/v3/order|fapi/v1/order", re.I)
    hits = []
    for p in list((REPO / "qlab").rglob("*.py")) + list((REPO / ".factory").rglob("*")):
        if p.is_file() and p.suffix in (".py", ".md", ".json"):
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if pat.search(line):
                    hits.append(f"{p.relative_to(REPO)}:{i}: {line.strip()}")
    assert hits == []
    trader = (REPO / ".factory" / "droids" / "trader.md").read_text(encoding="utf-8")
    tools = re.search(r"^tools:\s*(\[.*\])", trader, re.M).group(1)
    assert "WebFetch" not in tools and "WebSearch" not in tools
