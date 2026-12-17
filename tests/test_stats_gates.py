"""Placebo / reality-check gates, ledger attempts -> DSR N, originality gate, probability metrics."""
import json
import math

import numpy as np
import pandas as pd
import pytest
import yaml

from qlab import cli
from qlab.core import integrity, stats
from qlab.core.lab import Lab, required_gates_for
from qlab.core.summary import lab_summary
from qlab.plugins import gate_placebo, ledger_attempts, metrics_proba
from qlab.plugins.gate_originality import prior_return_streams

from conftest import make, new_hypothesis

HID = "btc-sma-50-200"


def _gate(out, name):
    return next(g for g in out["gates"] if g["gate"] == name)


def _with_validation(lab_dir, hid, validation, **changes):
    return new_hypothesis(lab_dir, hid, validation=validation, **changes)


# ---------------------------------------------------------------------------------------------
# 1a. circular-shift placebo
# ---------------------------------------------------------------------------------------------
def _toy(T=600, skill=True, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2020-01-01", periods=T, tz="UTC")
    a = pd.Series(rng.normal(0, 0.01, T), index=idx)
    if skill:   # weight decided at t-1 knows the sign of the return at t
        w = pd.DataFrame({"X": np.sign(a.shift(-1)).fillna(0.0)})
    else:
        w = pd.DataFrame({"X": np.sign(rng.normal(size=T))}, index=idx)

    def ev(wk):
        return (wk["X"].shift(1) * a).iloc[1:]
    return w, ev


def test_placebo_detects_timing_skill_and_not_noise():
    for skill, check in ((True, lambda p: p <= 0.02), (False, lambda p: p > 0.05)):
        w, ev = _toy(skill=skill)
        obs = gate_placebo._metric(ev(w), "sharpe", 252)
        out = gate_placebo.circular_shift_placebo(w, ev, np.ones(len(w), bool), obs, n=99, seed=1)
        assert check(out["p"]), out
        assert out["min_offset"] >= 60 and out["max_offset"] <= len(w) - 60   # near-zero shifts excluded
    w, ev = _toy()
    a = gate_placebo.circular_shift_placebo(w, ev, np.ones(len(w), bool), 1.0, n=30, seed=7)
    b = gate_placebo.circular_shift_placebo(w, ev, np.ones(len(w), bool), 1.0, n=30, seed=7)
    assert a == b                                                               # seeded
    short = gate_placebo.circular_shift_placebo(w.iloc[:30], ev, np.ones(30, bool), 1.0, n=10)
    assert short["p"] is None


def test_placebo_gate_end_to_end_is_required_when_configured(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    hid = _with_validation(lab_dir, "bh-placebo", {"placebo": {"n": 19, "seed": 3, "min_block": 20}},
                           strategy={"name": "buy_and_hold", "params": {}})
    p.seal(hid)
    assert "placebo" in required_gates_for(integrity.load_sealed(lab, hid, "insample")[0])
    out = p.run(hid)
    g = _gate(out, "placebo")
    assert g["status"] == "FAIL" and out["metrics"]["placebo_p"] == 1.0   # constant weights: no timing skill
    hid2 = _with_validation(lab_dir, "sma-placebo", {"placebo": {"n": 19, "seed": 3}})
    p.seal(hid2)
    out2 = p.run(hid2)
    g2 = _gate(out2, "placebo")
    assert g2["status"] in ("PASS", "FAIL") and 0 < out2["metrics"]["placebo_p"] <= 1
    assert g2["data"]["n"] == 19


def test_unknown_validation_key_still_refused_and_unmounted_gate_errors(lab_dir):
    lab, ctx = make(lab_dir)
    _with_validation(lab_dir, "typo", {"placeboo": {}})
    with pytest.raises(integrity.SealError, match="unknown validation keys"):
        ctx.get("pipeline").seal("typo")
    hid = _with_validation(lab_dir, "needs-placebo", {"placebo": {"n": 9}})
    ctx.get("pipeline").seal(hid)
    cfg = yaml.safe_load((lab_dir / "lab.yaml").read_text())
    cfg["plugins"] = [x for x in cfg["plugins"] if x != "gate.placebo"]
    (lab_dir / "lab.yaml").write_text(yaml.safe_dump(cfg))
    lab2, ctx2 = make(lab_dir)
    out = ctx2.get("pipeline").run(hid)
    assert out["verdict"] == "ERROR"
    assert "placebo" in _gate(out, "core.required_gates")["detail"]


# ---------------------------------------------------------------------------------------------
# 1b. SPA / Reality Check / StepM (arch)
# ---------------------------------------------------------------------------------------------
def test_reality_check_tests_on_synthetic_models():
    pytest.importorskip("arch")
    rng = np.random.default_rng(0)
    T = 1500
    noise = pd.DataFrame(rng.normal(0, 0.01, (T, 5)), columns=[f"n{i}" for i in range(5)])
    good = noise.copy()
    good["edge"] = rng.normal(0.002, 0.01, T)
    out = gate_placebo.reality_check_tests(good, 0.0, reps=300, seed=1)
    assert out["spa_p"] < 0.05 and out["rc_p"] < 0.05 and "edge" in out["stepm_superior"]
    assert out["block_size"] >= 1 and out["n_models"] == 6
    null = gate_placebo.reality_check_tests(noise, 0.0, reps=300, seed=1)
    assert null["spa_p"] > 0.05 and null["stepm_superior"] == []
    with pytest.raises(ValueError):
        gate_placebo.reality_check_tests(noise.iloc[:10], 0.0, reps=10)


def test_reality_check_gate_end_to_end_and_missing_arch(lab_dir, monkeypatch):
    pytest.importorskip("arch")
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    hid = _with_validation(lab_dir, "sma-rc", {"param_grid": {"fast": [20, 50]},
                                               "reality_check": {"reps": 200, "seed": 2, "benchmark": "asset"}})
    p.seal(hid)
    out = p.run(hid)
    g = _gate(out, "reality_check")
    assert g["status"] in ("PASS", "FAIL")
    assert g["data"]["n_models"] == 2 and 0 <= out["metrics"]["spa_p"] <= 1 and "rc_p" in out["metrics"]
    monkeypatch.setattr(gate_placebo, "_import_arch", lambda: None)
    hid2 = _with_validation(lab_dir, "sma-rc2", {"reality_check": {"reps": 50}})
    p.seal(hid2)
    out2 = p.run(hid2)
    g2 = _gate(out2, "reality_check")
    assert g2["status"] == "ERROR" and "pip install" in g2["detail"] and out2["verdict"] == "ERROR"


# ---------------------------------------------------------------------------------------------
# 2. ledger attempts -> DSR N, evaporation curve
# ---------------------------------------------------------------------------------------------
def q(lab_dir, *argv):
    return cli.main(["--root", str(lab_dir), *argv])


def test_shown_variants_are_recorded_and_raise_dsr_n(lab_dir, capsys):
    lab = Lab(lab_dir)
    assert q(lab_dir, "show", HID, "--brief") == 0
    assert q(lab_dir, "show", HID, "--brief") == 0                  # same spec: no new record
    att = integrity.attempts_ledger(lab)
    assert len(att.entries()) == 1 and integrity.Ledger(lab.ledger_path).entries() == []
    path = lab_dir / "hypotheses" / f"{HID}.yaml"
    spec = yaml.safe_load(path.read_text())
    spec["title"] = "reworded only"
    path.write_text(yaml.safe_dump(spec))
    assert q(lab_dir, "show", HID) == 0
    assert len(att.entries()) == 1                                   # wording is not a variant
    for fast in (20, 30):                                            # two parameter variants shown
        spec["strategy"]["params"]["fast"] = fast
        path.write_text(yaml.safe_dump(spec))
        assert q(lab_dir, "show", HID) == 0
    spec["strategy"]["params"]["fast"] = 50
    path.write_text(yaml.safe_dump(spec))
    assert q(lab_dir, "new", "abandoned", "--from", "examples/btc-sma-50-200.yaml") == 0
    ledger_attempts.record_exploratory(lab, "looked at a chart")
    la = integrity.lab_attempts(lab)
    # btc-sma: 3 fingerprints (fast 50/20/30), abandoned: 1, exploratory: 1, nothing sealed yet
    assert la["total"] == 5 and la["sealed"] == 0 and la["exploratory"] == 1
    lab2, ctx = make(lab_dir)
    ctx.get("pipeline").seal(HID)
    out = ctx.get("pipeline").run(HID)
    m = out["metrics"]
    assert m["n_attempts_ledger"] == 5 and m["n_attempts_unsealed"] == 4
    assert m["n_trials"] == 1 + 4                                     # grid mode N (1) + unsealed attempts
    d = _gate(out, "dsr_holm")["data"]
    curve = d["evaporation"]
    assert any(pt["n_trials"] == 5 for pt in curve)
    dsrs = [pt["dsr"] for pt in curve]
    assert all(a >= b - 1e-12 for a, b in zip(dsrs, dsrs[1:]))        # DSR only falls as N grows
    assert math.isclose(next(pt["dsr"] for pt in curve if pt["n_trials"] == 5), m["dsr"])
    s = lab_summary(lab)
    assert s["attempts"] == 5 and s["hypotheses"][0]["insample"]["n_trials_now"] == 5
    capsys.readouterr()
    assert q(lab_dir, "audit") == 0
    assert "DSR vs N trials:" in capsys.readouterr().out
    rep = json.loads((lab_dir / "reports" / "audit.json").read_text())
    assert rep["hypotheses"][0]["evaporation"] and rep["unsealed_attempts"] == 4
    html = ctx.get("reporter").write(HID).read_text(encoding="utf-8")
    assert "DSR evaporation" in html


def test_without_attempt_records_n_is_unchanged(lab_dir):
    lab, ctx = make(lab_dir)
    ctx.get("pipeline").seal(HID)
    out = ctx.get("pipeline").run(HID)
    assert out["metrics"]["n_trials"] == 1 and out["metrics"]["n_attempts_unsealed"] == 0


def test_attempts_ledger_truncation_or_edit_is_detected(lab_dir):
    lab = Lab(lab_dir)
    assert q(lab_dir, "show", HID) == 0
    ledger_attempts.record_exploratory(lab, "peek")
    lab2, ctx = make(lab_dir)
    ctx.get("pipeline").seal(HID)
    assert integrity.verify_lab(lab)["ok"]
    seal = integrity.Ledger(lab.ledger_path).find("seal")[0]["payload"]
    assert seal["attempts_len"] == 2
    p = integrity.attempts_ledger(lab).path
    lines = p.read_text().splitlines()
    p.write_text(lines[0] + "\n")                                     # drop the exploratory record
    chk = integrity.verify_lab(lab)
    assert not chk["ok"] and any("attempts ledger" in x for x in chk["problems"])
    p.write_text("\n".join([lines[0], lines[1].replace("peek", "PEEK")]) + "\n")
    with pytest.raises(integrity.IntegrityError):
        integrity.lab_attempts(lab)
    out = ctx.get("pipeline").run(HID)
    assert out["verdict"] == "ERROR" and _gate(out, "dsr_holm")["status"] == "ERROR"


def test_dsr_evaporation_curve_shape():
    c = stats.dsr_evaporation(0.08, 1000, 0.0, 3.0, (), n_now=7)
    ns = [p["n_trials"] for p in c]
    assert ns[0] == 1 and 7 in ns and ns[-1] == 28 and ns == sorted(set(ns))
    assert c[0]["dsr"] > c[-1]["dsr"]


# ---------------------------------------------------------------------------------------------
# 3. originality / complexity
# ---------------------------------------------------------------------------------------------
def test_complexity_cap_refuses_seal(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    _with_validation(lab_dir, "no-cap", {"originality": {"max_corr": 0.9}})
    with pytest.raises(integrity.SealError, match="max_params must be declared"):
        p.seal("no-cap")
    _with_validation(lab_dir, "too-complex", {"originality": {"max_params": 1}})
    with pytest.raises(integrity.SealError, match="2 free parameters"):
        p.seal("too-complex")
    assert integrity.Ledger(lab.ledger_path).entries() == []


def test_duplicate_of_earlier_result_fails(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    v = {"originality": {"max_params": 2, "max_corr": 0.9}}
    a = _with_validation(lab_dir, "orig-a", v)
    p.seal(a)
    ga = _gate(p.run(a), "originality")
    assert ga["status"] == "PASS" and "no earlier" in ga["detail"]
    b = _with_validation(lab_dir, "orig-b", v, costs={"fee_bps": 10, "slippage_bps": 6})   # relabelled copy
    p.seal(b)
    out = p.run(b)
    gb = _gate(out, "originality")
    assert gb["status"] == "FAIL" and "duplicate of orig-a" in gb["detail"]
    assert out["metrics"]["max_abs_corr_prior"] > 0.99 and out["verdict"] == "FAIL"
    assert "originality" in required_gates_for(integrity.load_sealed(lab, b, "insample")[0])


def test_originality_never_reads_holdout_results(lab_dir):
    lab, ctx = make(lab_dir)
    ctx.get("pipeline").seal(HID)
    d = lab.result_dir(HID, "holdout")
    d.mkdir(parents=True)
    pd.DataFrame({"return": [0.01] * 100}, index=pd.date_range("2024-01-01", periods=100, tz="UTC")) \
        .rename_axis("time").to_csv(d / "series.csv")
    assert prior_return_streams(lab, exclude="other") == {}


# ---------------------------------------------------------------------------------------------
# 4. probability forecast metrics
# ---------------------------------------------------------------------------------------------
def test_brier_bss_ece_known_values(monkeypatch):
    p = np.array([0.9, 0.8, 0.3, 0.1, 0.6, 0.4])
    y = np.array([1, 1, 0, 0, 0, 1])
    bs = float(np.mean((p - y) ** 2))
    assert math.isclose(metrics_proba.brier_score(p, y), bs)
    assert math.isclose(metrics_proba.brier_skill_score(p, y), 1 - bs / 0.25)          # climatology 0.5
    assert math.isclose(metrics_proba.brier_skill_score(p, y, 0.5), 1 - bs / 0.25)
    assert metrics_proba.brier_skill_score([0.5, 0.5], [1, 1]) is None                 # BS_ref = 0
    t = metrics_proba.reliability_table(p, y, n_bins=2)
    assert list(t["count"]) == [3, 3]
    expected = 0.5 * abs(1 / 3 - (0.3 + 0.1 + 0.4) / 3) + 0.5 * abs(2 / 3 - (0.9 + 0.8 + 0.6) / 3)
    assert math.isclose(metrics_proba.expected_calibration_error(p, y, 2, "width"), expected)
    assert math.isclose(metrics_proba.expected_calibration_error(p, y, 2, "mass"), expected)
    assert math.isclose(metrics_proba.expected_calibration_error(p, y, 6, "mass"),
                        float(np.mean(np.abs(p - y))))
    tw = metrics_proba.reliability_table(p, y, n_bins=10)
    assert tw["count"].sum() == 6 and tw["mean_forecast"].isna().sum() == 10 - (tw["count"] > 0).sum()
    with pytest.raises(ValueError):
        metrics_proba.brier_score([1.2], [1])
    assert metrics_proba.brier_score([np.nan], [1]) is None
    import builtins
    real = builtins.__import__

    def no_sklearn(name, *a, **k):
        if name.startswith("sklearn"):
            raise ImportError(name)
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_sklearn)
    assert math.isclose(metrics_proba.brier_score(p, y), bs)                            # numpy fallback


def test_forecast_metrics_end_to_end(lab_dir):
    import shutil
    from conftest import REPO
    shutil.copy(REPO / "examples" / "btc-base-rate-forecast.yaml", lab_dir / "hypotheses" / "btc-base-rate-forecast.yaml")
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal("btc-base-rate-forecast")
    out = p.run("btc-base-rate-forecast")
    m = out["metrics"]
    for k in ("brier", "brier_skill", "ece", "ece_mass"):
        assert m[k] is not None and np.isfinite(m[k])
    assert 0.2 < m["brier"] < 0.3 and m["ece"] < 0.2
    crit = {c["metric"]: c["status"] for c in out["criteria"]}
    assert crit["ece"] in ("PASS", "FAIL") and crit["brier"] in ("PASS", "FAIL")
    rel = pd.read_csv(lab.result_dir("btc-base-rate-forecast", "insample") / "reliability.csv", index_col=0)
    assert rel["count"].sum() > 1000
    assert integrity.verify_lab(lab)["ok"]


def test_forecast_metric_without_forecast_is_error_and_lookahead_rejected(lab_dir):
    (lab_dir / "strategies" / "peek_proba.py").write_text(
        "from qlab.strategies.base import Strategy, strategy\n\n"
        "@strategy('peek_proba')\n"
        "class PeekProba(Strategy):\n"
        "    defaults = {}\n"
        "    def target_weights(self, bars):\n"
        "        return bars.close.notna().astype(float)\n"
        "    def predict_proba(self, bars):\n"
        "        c = bars.close\n"
        "        return (c.shift(-1) > c).astype(float)\n")
    cfg = yaml.safe_load((lab_dir / "lab.yaml").read_text())
    cfg["plugins"].append("strategy.peek_proba")
    (lab_dir / "lab.yaml").write_text(yaml.safe_dump(cfg))
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    crit = [{"metric": "brier", "op": "<=", "value": 0.25}]
    a = new_hypothesis(lab_dir, "sma-brier", metrics=["sharpe", "brier"], pass_criteria=crit)
    p.seal(a)
    out = p.run(a)
    assert out["metrics"]["brier"] is None and out["criteria"][0]["status"] == "ERROR"
    b = new_hypothesis(lab_dir, "peek", strategy={"name": "peek_proba", "params": {}},
                       metrics=["sharpe", "brier"], pass_criteria=crit)
    p.seal(b)
    out = p.run(b)
    assert out["verdict"] == "ERROR"
    assert "lookahead" in _gate(out, "core.compute")["detail"]
