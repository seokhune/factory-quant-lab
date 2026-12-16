import math

import numpy as np
import pandas as pd
import pytest

from qlab.core import integrity
from qlab.plugins.engine_portfolio import PortfolioEngine, rebalance_mask
from conftest import multi_bars

SPEC0 = {"portfolio": {"rebalance": "daily", "execution": "next_close", "max_gross": 1.0, "max_net": 1.0,
                       "max_weight": 1.0, "vol_target": None, "max_leverage": 1.0, "cash_rate_annual": 0.0},
         "cost_models": {"etf": {"fee_bps": 0, "slippage_bps": 0}, "crypto": {"fee_bps": 0, "slippage_bps": 0}},
         "costs": {"fee_bps": 0, "slippage_bps": 0}}


def spec(**over):
    s = {k: (dict(v) if isinstance(v, dict) else v) for k, v in SPEC0.items()}
    s["portfolio"] = {**SPEC0["portfolio"], **over.pop("portfolio", {})}
    s["cost_models"] = over.pop("cost_models", s["cost_models"])
    return s


def test_weights_to_pnl_next_close_timing():
    b = multi_bars({"A": [100, 110, 121, 121, 133.1], "B": [50, 50, 55, 55, 55]})
    w = pd.DataFrame({"A": 0.5, "B": 0.5}, index=b.index)
    out = PortfolioEngine().run(b, w, spec())
    r = out["returns"]
    # decided at close 0, traded at close 1 -> bars 0 and 1 earn nothing
    assert r.iloc[0] == 0.0 and r.iloc[1] == 0.0
    # bar 2 earns 0.5*10% + 0.5*10%
    assert r.iloc[2] == pytest.approx(0.10)
    # daily rebalance back to 50/50 at close 2: bar 4 = 0.5*10% + 0.5*0%
    assert r.iloc[4] == pytest.approx(0.05)


def test_costs_equal_turnover_times_bps():
    b = multi_bars({"A": [100.0] * 6, "B": [100.0] * 6})
    w = pd.DataFrame({"A": [1, 0, 1, 0, 1, 0], "B": 0.0}, index=b.index, dtype=float)
    s = spec(cost_models={"etf": {"fee_bps": 10, "slippage_bps": 5}})
    out = PortfolioEngine().run(b, w, s)
    turnover = out["turnover"].sum()
    total_cost = out["costs"].to_numpy().sum()
    assert total_cost == pytest.approx(turnover * 15 / 1e4)
    assert out["returns"].sum() == pytest.approx(-total_cost)
    assert len(out["trades"]) == 5 and set(out["trades"]["kind"]) <= {"entry", "exit", "resize"}


def test_per_asset_class_costs_and_drift():
    b = multi_bars({"A": [100, 100, 200, 200], "C": [10, 10, 10, 10]}, calendars={"C": "crypto"})
    w = pd.DataFrame({"A": 0.5, "C": 0.5}, index=b.index)
    s = spec(portfolio={"rebalance": "never"},
             cost_models={"etf": {"fee_bps": 1, "slippage_bps": 0}, "crypto": {"fee_bps": 20, "slippage_bps": 0}})
    out = PortfolioEngine().run(b, w, s)
    c = out["costs"]
    assert c["A"].sum() == pytest.approx(0.5 * 1 / 1e4) and c["C"].sum() == pytest.approx(0.5 * 20 / 1e4)
    # never rebalanced after entry: weights drift with prices (A doubles)
    held = out["positions"].iloc[3]
    assert held["A"] == pytest.approx(2 / 3, rel=1e-3) and held["C"] == pytest.approx(1 / 3, rel=1e-3)


def test_missing_return_on_held_asset_is_nan_and_closed_market_defers_trade():
    b = multi_bars({"A": [100, 100, 101, np.nan, 103, 104], "B": [10.0] * 6})
    sess = b.mask("session")
    sess.loc[b.index[1], "B"] = False          # B closed on the execution bar
    w = pd.DataFrame({"A": 0.5, "B": 0.5}, index=b.index)
    out = PortfolioEngine().run(b, w, spec(portfolio={"rebalance": "never"}))
    pos = out["positions"]
    assert pos.iloc[2]["A"] > 0 and pos.iloc[2]["B"] == 0       # B could not trade on bar 1
    assert pos.iloc[3]["B"] > 0                                  # filled on its next session
    assert math.isnan(out["returns"].iloc[3]) and math.isnan(out["returns"].iloc[4])
    assert not (out["returns"].isna() & (out["returns"] == 0)).any()


def test_nonmember_weight_forced_to_zero():
    b = multi_bars({"A": [100.0] * 5, "B": [100.0] * 5})
    mem = b.mask("member").copy()
    mem["B"] = False
    b.meta["masks"]["member"] = mem
    w = pd.DataFrame({"A": 0.5, "B": 0.5}, index=b.index)
    out = PortfolioEngine().run(b, w, spec())
    assert (out["positions"]["B"] == 0).all()


def test_caps_short_borrow_and_vol_target():
    rng = np.random.default_rng(0)
    n = 300
    a = 100 * np.cumprod(1 + rng.normal(0, 0.02, n))
    bb = 100 * np.cumprod(1 + rng.normal(0, 0.01, n))
    b = multi_bars({"A": a, "B": bb})
    w = pd.DataFrame({"A": 0.9, "B": -0.9}, index=b.index)
    s = spec(portfolio={"max_gross": 1.0, "max_weight": 0.8},
             cost_models={"etf": {"fee_bps": 0, "slippage_bps": 0, "borrow_bps_annual": 252}})
    out = PortfolioEngine().run(b, w, s)
    gross = out["positions"].abs().sum(axis=1)
    assert gross.max() <= 1.0 + 0.05          # cap at decision (+ drift between rebalances)
    assert out["financing"]["B"].iloc[5] > 0 and out["financing"]["A"].sum() == 0
    w2 = pd.DataFrame({"A": 0.5, "B": 0.5}, index=b.index)
    vt = spec(portfolio={"vol_target": 0.05, "vol_lookback": 63, "max_leverage": 2.0, "max_gross": 2.0})
    o2 = PortfolioEngine().run(b, w2, vt)
    realised = o2["returns"].iloc[100:].std() * math.sqrt(252)
    assert 0.03 < realised < 0.08
    assert o2["positions"].abs().sum(axis=1).max() <= 2.0 + 0.05


def test_next_open_splits_overnight_and_session():
    b = multi_bars({"A": [100, 100, 100, 100]}, opens={"A": [100, 100, 110, 110]})
    w = pd.DataFrame({"A": 1.0}, index=b.index)
    out = PortfolioEngine().run(b, w, spec(portfolio={"execution": "next_open"}))
    r = out["returns"]
    assert r.iloc[1] == 0.0                      # bought at open 1 (100), closed 100
    assert r.iloc[2] == pytest.approx(0.0)       # open 110 -> close 100 vs prev close 100: net 0
    assert out["positions"].iloc[2]["A"] == pytest.approx(1.0)


def test_rebalance_masks():
    idx = pd.bdate_range("2024-01-01", "2024-03-31", tz="UTC")
    m = rebalance_mask(idx, "monthly")
    assert m.sum() == 3 and idx[m][0].day == 31
    assert rebalance_mask(idx, "weekly").sum() == len(set(idx.tz_localize(None).to_period("W")))
    assert rebalance_mask(idx, "never").sum() == 0 and rebalance_mask(idx, "daily").all()


def test_baseline_strategies_are_causal():
    from qlab.strategies.equal_weight import EqualWeight
    from qlab.strategies.fixed_weights import SixtyForty
    from qlab.strategies.inverse_vol import InverseVol
    rng = np.random.default_rng(1)
    n = 200
    b = multi_bars({"SPY": 100 * np.cumprod(1 + rng.normal(0, 0.01, n)),
                    "TLT": 100 * np.cumprod(1 + rng.normal(0, 0.005, n))})
    for strat in (EqualWeight(), SixtyForty(), InverseVol(lookback=20)):
        w = integrity.causality_probe(strat, b)
        assert (w.abs().sum(axis=1, min_count=1).dropna() <= 1 + 1e-9).all()
    iv = InverseVol(lookback=20).target_weights(b).dropna()
    assert (iv["TLT"] > iv["SPY"]).mean() > 0.9            # lower vol -> higher weight
    assert iv.sum(axis=1).round(9).eq(1).all()
    sf = SixtyForty().target_weights(b)
    assert sf["SPY"].iloc[-1] == pytest.approx(0.6) and sf["TLT"].iloc[-1] == pytest.approx(0.4)


def test_inverse_vol_ignores_stale_days():
    from qlab.strategies.inverse_vol import InverseVol
    rng = np.random.default_rng(3)
    n = 80
    x = 100 * np.cumprod(1 + rng.normal(0, 0.01, n))
    y = 100 * np.cumprod(1 + rng.normal(0, 0.01, n))
    y[::2] = np.r_[y[0], y[1:-1:2]][: len(y[::2])]   # even rows repeat the previous price (closed day)
    b = multi_bars({"X": x, "Y": y})
    st = b.mask("stale").copy()
    st.iloc[2::2, 1] = True                           # those rows are carried values
    b.meta["masks"]["stale"] = st
    w = InverseVol(lookback=20).target_weights(b).iloc[-1]
    assert w.notna().all()            # Y still has 20 session returns although only half the rows
    # if the carried zero returns were counted, Y's vol would be biased down; measured on sessions it is not
    r = pd.Series(y).pct_change()
    naive = r.iloc[-20:].std()
    honest = r[~st["Y"].to_numpy()].dropna().iloc[-20:].std()
    assert honest > naive
