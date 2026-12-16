import numpy as np
import pandas as pd
import pytest

from qlab.core import stats
from qlab.core.validation import leakage, purged_kfold_splits, walk_forward_splits


def test_purged_kfold_has_no_leakage_naive_kfold_does():
    n, h, e = 500, 5, 10
    splits = purged_kfold_splits(n, k=5, label_horizon=h, embargo_bars=e)
    assert len(splits) == 5
    assert leakage(splits, h, e) == 0
    for tr, te in splits:
        a, b = te.min(), te.max()
        assert not np.any((tr + h >= a) & (tr <= b))                 # purged
        assert not np.any((tr > b) & (tr <= b + e))                   # embargoed
        assert len(set(tr) & set(te)) == 0
    naive = [(np.setdiff1d(np.arange(n), te), te) for _, te in splits]
    assert leakage(naive, h, e) > 0


def test_walk_forward_splits_are_forward_and_disjoint():
    s = walk_forward_splits(1000, n_splits=4, min_train=400, mode="anchored")
    assert len(s) == 4
    tests = [te for _, te in s]
    for tr, te in s:
        assert tr.max() < te.min()
    allt = np.concatenate(tests)
    assert len(allt) == len(set(allt)) and allt.max() == 999
    r = walk_forward_splits(1000, n_splits=4, min_train=400, mode="rolling", train_size=300)
    assert all(len(tr) == 300 for tr, _ in r)
    assert walk_forward_splits(100, 4, 400) == []


def _noise(T, N, seed):
    return pd.DataFrame(np.random.default_rng(seed).normal(0, 0.01, (T, N)))


def test_pbo_known_skill_vs_null_vs_overfit():
    T, N = 1600, 20
    null = stats.pbo_cscv(_noise(T, N, 1), n_blocks=10)
    assert 0.25 < null["pbo"] < 0.75                       # pure noise: IS winner is a coin flip OOS
    skill = _noise(T, N, 2)
    skill[0] += 0.004                                      # one config with a real, persistent edge
    s = stats.pbo_cscv(skill, n_blocks=10)
    assert s["pbo"] < 0.05
    # known overfit: the configs that look best in one half are built to be worst in the other
    rng = np.random.default_rng(3)
    base = rng.normal(0, 0.01, (T, N))
    blocks = np.repeat(np.arange(10), T // 10)
    sign = np.where(blocks % 2 == 0, 1.0, -1.0)[:, None]
    drift = np.linspace(-0.003, 0.003, N)[None, :] * sign
    over = stats.pbo_cscv(pd.DataFrame(base + drift), n_blocks=10)
    assert over["pbo"] > 0.9
    assert stats.pbo_cscv(_noise(T, 1, 4))["pbo"] is None   # undefined -> None, not 0


def test_effective_trials_clusters_correlated_series():
    rng = np.random.default_rng(5)
    T = 800
    cols = {}
    for c in range(3):                       # 3 independent families x 4 near-identical variants
        f = rng.normal(0, 0.01, T)
        for v in range(4):
            cols[f"f{c}v{v}"] = f + rng.normal(0, 0.001, T)
    eff = stats.effective_trials(pd.DataFrame(cols), rho=0.5)
    assert eff["n_raw"] == 12 and eff["n_eff"] == 3
    assert 2.5 < eff["n_eff_eigen"] < 4.0
    ind = stats.effective_trials(_noise(T, 6, 6), rho=0.5)
    assert ind["n_eff"] == 6
    short = pd.DataFrame({"a": rng.normal(size=T), "b": [np.nan] * (T - 5) + list(rng.normal(size=5))})
    assert stats.effective_trials(short)["n_eff"] == 2     # unknown correlation -> independent


def test_effective_trials_feed_dsr_monotonically():
    kw = dict(sr=0.08, n_obs=1000, skew=0.0, kurt=3.0)
    d_eff = stats.deflated_sharpe(kw["sr"], kw["n_obs"], kw["skew"], kw["kurt"], 3)["dsr"]
    d_raw = stats.deflated_sharpe(kw["sr"], kw["n_obs"], kw["skew"], kw["kurt"], 12)["dsr"]
    assert d_raw < d_eff
