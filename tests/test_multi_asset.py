"""End-to-end multi-asset tests on the bundled sample CSVs (offline)."""
import json
import shutil

import pandas as pd
import pytest
import yaml

from qlab.core import integrity, universe
from qlab.core.summary import lab_summary
from conftest import force_writable, make

EX = "multi-inverse-vol"


def _draft(lab_dir, hid=EX, **changes):
    spec = yaml.safe_load((lab_dir / "examples" / f"{EX}.yaml").read_text())
    spec["id"] = hid
    for k, v in changes.items():
        spec[k] = v
    (lab_dir / "hypotheses" / f"{hid}.yaml").write_text(yaml.safe_dump(spec, sort_keys=False))
    return hid


def _set_plugins(lab_dir, fn):
    cfg = yaml.safe_load((lab_dir / "lab.yaml").read_text())
    cfg["plugins"] = fn(cfg["plugins"])
    (lab_dir / "lab.yaml").write_text(yaml.safe_dump(cfg))


def test_example_end_to_end_report_and_verify(lab_dir):
    _draft(lab_dir)
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    s = p.seal(EX)
    sealed = integrity.load_sealed(lab, EX, "insample")[0]
    assert set(sealed["cost_models"]) == {"etf", "crypto", "fx"}      # per-class costs sealed explicitly
    assert sealed["universe"]["calendar_policy"]["grid"] == "business_days"
    out = p.run(EX)
    seen = {g["gate"] for g in out["gates"]}
    assert {"universe_pit", "walk_forward", "purged_cv", "pbo", "dsr_holm"} <= seen
    assert out["verdict"] in ("PASS", "FAIL")                           # computed, not ERROR
    m = out["metrics"]
    assert m["n_trials"] >= 1 and m["grid_trials_raw"] == 5 and m["pbo"] is not None
    res_dir = lab_dir / "results" / EX / "insample"
    for f in ("weights", "contrib", "costs", "prices", "trials"):
        assert (res_dir / f"{f}.csv").exists()
    w = pd.read_csv(res_dir / "weights.csv", index_col=0, parse_dates=True)
    assert w.index.max() < pd.Timestamp("2024-01-01", tz="UTC")       # holdout never loaded
    p.report(EX)
    html = (lab_dir / "reports" / EX / "report.html").read_text(encoding="utf-8")
    for needle in ("Weights over time", "Correlation of daily asset returns", "Attribution per asset class",
                   "Rolling Sharpe", "Rolling volatility", "Monthly returns", "Candles", "CandlestickSeries",
                   "Walk-forward folds", "Purged + embargoed", "PBO (CSCV)", "Universe coverage",
                   s["seal_hash"], "not investment advice", "BTC-USD"):
        assert needle in html, needle
    idx = (lab_dir / "reports" / "index.html").read_text(encoding="utf-8")
    assert "crypto, etf, fx" in idx and "Asset-class coverage" in idx
    assert integrity.verify_lab(lab)["ok"]
    # tampering with an extra result file is detected
    force_writable(res_dir / "weights.csv")
    (res_dir / "weights.csv").write_text("time,SPY\n")
    chk = integrity.verify_lab(lab)
    assert not chk["ok"] and any("weights.csv" in x for x in chk["problems"])
    assert lab_summary(lab)["hypotheses"][0]["corrected"] == "ERROR"


def test_multi_asset_requires_universe_pit_gate(lab_dir):
    _set_plugins(lab_dir, lambda ps: [x for x in ps if x != "gate.universe_pit"])
    _draft(lab_dir, validation=None)
    spec = yaml.safe_load((lab_dir / "hypotheses" / f"{EX}.yaml").read_text())
    spec.pop("validation")
    (lab_dir / "hypotheses" / f"{EX}.yaml").write_text(yaml.safe_dump(spec))
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal(EX)
    out = p.run(EX)
    assert out["verdict"] == "ERROR"
    assert any(g["gate"] == "core.required_gates" and "universe_pit" in g["detail"] for g in out["gates"])


def test_configured_validation_gate_must_be_mounted(lab_dir):
    _set_plugins(lab_dir, lambda ps: [x for x in ps if x != "gate.pbo"])
    _draft(lab_dir)
    lab, ctx = make(lab_dir)
    with pytest.raises(integrity.SealError, match="gate.pbo is not mounted"):
        ctx.get("pipeline").seal(EX)


def test_validation_gate_unmounted_after_seal_is_error(lab_dir):
    _draft(lab_dir)
    lab, ctx = make(lab_dir)
    ctx.get("pipeline").seal(EX)
    _set_plugins(lab_dir, lambda ps: [x for x in ps if x != "gate.walk_forward"])
    lab, ctx = make(lab_dir)
    out = ctx.get("pipeline").run(EX)
    assert out["verdict"] == "ERROR"


def test_universe_validation_rules(lab_dir):
    lab, ctx = make(lab_dir)
    spec = yaml.safe_load((lab_dir / "examples" / f"{EX}.yaml").read_text())
    u = spec["universe"]
    assert universe.validate_universe(u, ctx, lab) == []
    bad = json.loads(json.dumps(u))
    bad.pop("survivorship")
    assert any("survivorship" in e for e in universe.validate_universe(bad, ctx, lab))
    bad = json.loads(json.dumps(u))
    bad["assets"][0]["currency"] = "EUR"
    assert any("no universe.fx.EUR" in e for e in universe.validate_universe(bad, ctx, lab))
    bad = json.loads(json.dumps(u))
    del bad["assets"][1]["asset_class"]
    assert any("asset_class" in e for e in universe.validate_universe(bad, ctx, lab))
    spec["portfolio"]["execution"] = "next_open"
    spec["id"] = EX
    errs = integrity.validate_spec(lab, ctx, spec, EX)
    assert any("next_open needs one shared calendar" in e for e in errs)


def test_pit_membership_and_survivorship(lab_dir, tmp_path):
    lab, ctx = make(lab_dir)
    grid = pd.bdate_range("2020-01-01", "2020-12-31")
    mem = pd.DataFrame({"symbol": ["A", "B"], "start": pd.to_datetime(["2020-01-01", "2020-06-01"]),
                        "end": pd.to_datetime(["2020-12-31", None])})
    m = universe.membership_mask(mem, grid, ["A", "B"])
    assert not m.loc["2020-05-29", "B"] and m.loc["2020-06-01", "B"]
    # B delists (data stops) while still a member -> survivorship problem, never a silent drop
    from conftest import multi_bars
    n = len(grid)
    import numpy as np
    b_px = list(np.linspace(10, 20, n))
    for i in range(200, n):
        b_px[i] = float("nan")
    bars = multi_bars({"A": list(np.linspace(1, 2, n)), "B": b_px}, start="2020-01-01")
    bars.meta["masks"]["member"] = universe.membership_mask(mem, bars.index.tz_localize(None), ["A", "B"]).set_axis(bars.index)
    probs = universe.survivorship_problems(bars)
    assert probs and "B" in probs[0] and "survivorship" in probs[0]
    inv = universe.investable(bars)
    assert not inv.loc[bars.index[50], "B"]          # before membership start: not investable
    assert inv.loc[bars.index[150], "B"]


def test_multi_asset_load_never_reaches_holdout(lab_dir):
    lab, ctx = make(lab_dir)
    spec = yaml.safe_load((lab_dir / "examples" / f"{EX}.yaml").read_text())
    spec["id"] = EX
    spec = integrity.normalise_spec(lab, spec)
    bars = integrity.load_bars_guarded(lab, ctx, spec, "insample")
    assert bars.index.max() < pd.Timestamp("2024-01-01", tz="UTC")
    assert bars.is_multi and set(bars.assets) == {"SPY", "TLT", "GLD", "BTC-USD", "EURUSD=X"}
    cov = {c["symbol"]: c for c in universe.coverage(bars)}
    assert cov["SPY"]["stale"] > 0 and cov["BTC-USD"]["stale"] == 0     # holidays carried for NYSE only
    assert cov["EURUSD=X"]["missing"] > 0                                 # real gaps stay NaN
    spec["period"]["end"] = "2024-06-30"
    with pytest.raises(integrity.HoldoutError):
        integrity.load_bars_guarded(lab, ctx, spec, "insample")


def test_effective_dsr_mode(lab_dir):
    cfg = yaml.safe_load((lab_dir / "lab.yaml").read_text())
    cfg["lab"]["dsr_trials"] = "effective"
    (lab_dir / "lab.yaml").write_text(yaml.safe_dump(cfg))
    _draft(lab_dir)
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal(EX)
    r = p.run(EX)
    assert r["metrics"]["n_trials"] >= 1 and "trial_clusters" in r["metrics"]
    s = lab_summary(lab)
    assert s["dsr_trials"] == "effective" and s["effective_trials"] >= 1
