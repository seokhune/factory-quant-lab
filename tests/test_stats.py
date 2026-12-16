import math

from qlab.core import stats

from conftest import make, new_hypothesis


def test_dsr_decreases_with_attempts():
    kw = dict(sr=0.06, n_obs=1500, skew=0.0, kurt=3.0)
    vals = [stats.deflated_sharpe(kw["sr"], kw["n_obs"], kw["skew"], kw["kurt"], n)["dsr"] for n in (1, 5, 20, 100)]
    assert all(a > b for a, b in zip(vals, vals[1:]))
    assert math.isclose(vals[0], stats.psr(0.06, 0.0, 1500, 0.0, 3.0))


def test_dsr_undefined_is_none():
    assert stats.deflated_sharpe(None, 100, 0.0, 3.0, 3)["dsr"] is None
    assert stats.psr(0.1, 0.0, 2, 0.0, 3.0) is None


def test_holm():
    out = stats.holm({"a": 0.01, "b": 0.04, "c": 0.03, "d": None}, alpha=0.05)
    assert out["a"]["reject"] is True
    assert out["c"]["reject"] is False and out["b"]["reject"] is False
    assert out["d"]["p_adj"] is None and out["d"]["reject"] is False
    assert math.isclose(out["a"]["p_adj"], 0.03)


def test_attempt_count_feeds_dsr(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal("btc-sma-50-200")
    r1 = p.run("btc-sma-50-200")
    hid = new_hypothesis(lab_dir, "btc-sma-30-150", strategy={"name": "sma_cross", "params": {"fast": 30, "slow": 150}})
    s2 = p.seal(hid)
    assert s2["attempt_no"] == 2
    r2 = p.run(hid)
    assert r1["metrics"]["n_trials"] == 1 and r2["metrics"]["n_trials"] == 2
    from qlab.core.summary import lab_summary
    s = lab_summary(lab)
    assert s["attempts"] == 2
    first = next(h for h in s["hypotheses"] if h["id"] == "btc-sma-50-200")
    # with more attempts the same result is deflated harder than at run time
    assert first["insample"]["dsr_now"] < r1["metrics"]["dsr"]
    assert all("holm" in h["insample"] for h in s["hypotheses"])
