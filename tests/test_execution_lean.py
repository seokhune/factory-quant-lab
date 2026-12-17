"""execution.lean: LEAN-ported fill rules, fees, volume-share slippage, stops, perpetual funding."""
import math

import numpy as np
import pandas as pd
import pytest

from qlab.core.context import Context
from qlab.core.types import Asset, Bars
from qlab.plugins import execution_lean as xl
from qlab.plugins.engine_portfolio import PortfolioEngine

P0 = {"rebalance": "daily", "execution": "next_close", "max_gross": 1.0, "max_net": 1.0, "max_weight": 1.0,
      "vol_target": None, "max_leverage": 1.0, "cash_rate_annual": 0.0, "capital": 1_000_000}


def bars(o, h, lo, c, v=None, start="2024-01-01", cls="crypto", sym="X"):
    idx = pd.date_range(start, periods=len(c), freq="D", tz="UTC")
    f = lambda x: pd.DataFrame({sym: np.asarray(x, float)}, index=idx)
    frames = {"open": f(o), "high": f(h), "low": f(lo), "close": f(c),
              "volume": f(v if v is not None else [1e9] * len(c))}
    stale = pd.DataFrame(False, index=idx, columns=[sym])
    masks = {"stale": stale, "missing": stale.copy(), "session": ~stale, "member": ~stale}
    return Bars(frames, "1d", 365, {"assets": {sym: Asset(sym, "csv", asset_class=cls)}, "masks": masks,
                                    "base_currency": "USD", "policy": {"grid": "calendar_days"}})


def spec(xm=None, fee=10.0, slip=5.0, **p):
    s = {"portfolio": {**P0, **p}, "cost_models": {"crypto": {"fee_bps": fee, "slippage_bps": slip}},
         "costs": {"fee_bps": fee, "slippage_bps": slip}}
    if xm is not None:
        s["execution_model"] = {"name": "lean", **xm}
    return s


def ctx_with_lean():
    ctx = Context()
    ctx.mount("execution.lean", xl, {})
    return ctx


def const_w(b, val=1.0):
    return pd.DataFrame({"X": val}, index=b.index)


# -- pure rules ----------------------------------------------------------------------------------
def test_stop_market_fill_rules():
    assert xl.stop_market_fill("sell", 95, 100, 101, 96) is None
    assert xl.stop_market_fill("sell", 95, 100, 101, 94) == 95            # traded through -> stop price
    assert xl.stop_market_fill("sell", 95, 90, 92, 88) == 90              # gap below -> worse: open
    assert xl.stop_market_fill("buy", 105, 110, 112, 109) == 110          # gap above for buy stop
    assert xl.stop_market_fill("sell", 95, 100, 101, 94, slip=0.5) == 94.5


def test_limit_fill_needs_trade_through():
    assert xl.limit_fill("buy", 100, 101, 102, 100) is None               # touching is not enough
    assert xl.limit_fill("buy", 100, 101, 102, 99.9) == 100
    assert xl.limit_fill("buy", 100, 98, 101, 97) == 98                   # favourable gap -> open
    assert xl.limit_fill("sell", 100, 99, 100, 98) is None
    assert xl.limit_fill("sell", 100, 103, 104, 99) == 103


def test_volume_share_slippage_capped_and_fee_side():
    assert xl.volume_share_slippage(10, 1000) == pytest.approx(0.01 ** 2 * 0.1)
    assert xl.volume_share_slippage(1e9, 1000) == pytest.approx(0.025 ** 2 * 0.1)   # capped by volume_limit
    assert math.isnan(xl.volume_share_slippage(10, 0)) and math.isnan(xl.volume_share_slippage(10, float("nan")))
    assert xl.maker_or_taker("limit") == "maker" and xl.maker_or_taker("market") == "taker"


# -- engine integration --------------------------------------------------------------------------
def _flat(n=8, px=100.0):
    c = [px * (1.01 ** i) for i in range(n)]
    return bars(c, [x * 1.02 for x in c], [x * 0.98 for x in c], c)


def test_default_engine_unchanged_and_fixed_market_model_matches():
    b = _flat()
    w = const_w(b, 0.5)
    base = PortfolioEngine().run(b, w, spec())
    with_ctx = PortfolioEngine(ctx_with_lean()).run(b, w, spec())
    pd.testing.assert_series_equal(base["returns"], with_ctx["returns"])
    same = PortfolioEngine(ctx_with_lean()).run(b, w, spec({"slippage": {"model": "fixed"}}))
    np.testing.assert_allclose(same["returns"].to_numpy(), base["returns"].to_numpy(), atol=1e-12)


def test_configured_model_must_be_mounted_and_valid():
    b = _flat()
    with pytest.raises(RuntimeError):
        PortfolioEngine().run(b, const_w(b), spec({}))                    # no plugin context
    with pytest.raises(LookupError):
        PortfolioEngine(Context()).run(b, const_w(b), spec({}))           # plugin not mounted
    with pytest.raises(ValueError, match="order_type"):
        PortfolioEngine(ctx_with_lean()).run(b, const_w(b), spec({"order_type": "iceberg"}))
    assert xl.validate({"name": "lean", "bogus": 1}) and xl.validate({"fees": {"crypto": {"maker_bps": -1}}})


def test_maker_taker_fees_per_asset_class():
    b = _flat()
    w = const_w(b, 1.0)
    fees = {"crypto": {"maker_bps": 2, "taker_bps": 4}}
    out = PortfolioEngine(ctx_with_lean()).run(b, w, spec({"fees": fees, "slippage": {"model": "fixed"}}, slip=0))
    assert out["costs"]["X"].sum() == pytest.approx(4e-4)                 # one taker entry


def test_volume_share_slippage_in_engine_and_missing_volume():
    c = [100.0] * 6
    b = bars(c, c, c, c, v=[1000.0] * 6)
    w = const_w(b, 1.0)
    # 1,000,000 notional / 100 = 10,000 units vs volume 1,000 -> capped share 0.025 -> 0.625 bps
    out = PortfolioEngine(ctx_with_lean()).run(b, w, spec({"slippage": {"model": "volume_share"}}, fee=0))
    assert out["costs"]["X"].sum() == pytest.approx(0.025 ** 2 * 0.1)
    b2 = bars(c, c, c, c, v=[float("nan")] * 6)
    with pytest.raises(ValueError, match="volume"):
        PortfolioEngine(ctx_with_lean()).run(b2, w, spec({"slippage": {"model": "volume_share"}}))
    ok = PortfolioEngine(ctx_with_lean()).run(
        b2, w, spec({"slippage": {"model": "volume_share", "missing_volume": "fixed"}}, fee=0, slip=5))
    assert ok["costs"]["X"].sum() == pytest.approx(5e-4)


def test_limit_order_waits_until_price_trades_through():
    c = [100, 100, 100, 100, 100, 100]
    lo = [99.5, 100, 100, 99, 100, 100]          # bar 3 trades below the 100 limit
    b = bars(c, [101] * 6, lo, c)
    w = const_w(b, 1.0)
    out = PortfolioEngine(ctx_with_lean()).run(b, w, spec({"order_type": "limit",
                                                           "fees": {"crypto": {"maker_bps": 1, "taker_bps": 5}}}))
    tr = out["trades"]
    assert len(tr) == 1 and tr["time"].iloc[0] == b.index[3] and tr["price"].iloc[0] == 100
    pos = out["positions"]["X"]
    assert pos.iloc[3] == 0 and pos.iloc[4] == pytest.approx(1.0)        # held only after the fill
    assert tr["cost"].iloc[0] == pytest.approx(1e-4)                      # maker fee, filled at mark
    none = PortfolioEngine(ctx_with_lean()).run(bars(c, [101] * 6, c, c), w, spec({"order_type": "limit"}))
    assert none["trades"].empty and (none["positions"]["X"] == 0).all()


def test_stop_loss_fills_at_open_on_gap_and_goes_flat():
    c = [100, 100, 100, 100, 90, 90, 90]
    o = [100, 100, 100, 100, 88, 90, 90]        # bar 4 gaps below the 95 stop
    lo = [99, 99, 99, 99, 87, 89, 89]
    b = bars(o, [101] * 7, lo, c)
    w = pd.DataFrame({"X": 1.0}, index=b.index)
    w.iloc[4:] = 0.0                             # strategy itself exits later; the stop must fire first
    out = PortfolioEngine(ctx_with_lean()).run(
        b, w, spec({"stop_loss_pct": 0.05, "slippage": {"model": "fixed"}}, fee=0, slip=0))
    tr = out["trades"]
    stop = tr[tr["kind"] == "stop"]
    assert len(stop) == 1 and stop["time"].iloc[0] == b.index[4] and stop["price"].iloc[0] == 88
    r = out["returns"]
    # entry at close of bar 1 (100); bar 4: marked to close 90 then sold at 88 -> total -12%
    assert r.iloc[4] == pytest.approx(-0.12, abs=1e-9)
    assert out["positions"]["X"].iloc[5] == 0.0


def _funding_csv(tmp_path, times, rates):
    p = tmp_path / "funding.csv"
    pd.DataFrame({"calc_time": [int(t.timestamp() * 1000) for t in times], "last_funding_rate": rates}).to_csv(p, index=False)
    return p


def test_funding_charged_on_held_positions_and_missing_is_nan(tmp_path):
    b = _flat(6)
    times = [b.index[0] + pd.Timedelta(hours=8 * k) for k in range(3 * 6)]
    p = _funding_csv(tmp_path, times, [0.0001] * len(times))
    w = const_w(b, -0.5)                                                  # short receives positive funding
    cfg = {"funding": {"X": {"path": str(p)}}, "slippage": {"model": "fixed"}}
    out = PortfolioEngine(ctx_with_lean()).run(b, w, spec(cfg, fee=0, slip=0))
    fin = out["financing"]["X"]
    assert fin.iloc[0] == 0 and fin.iloc[1] == 0                         # nothing held yet
    assert fin.iloc[3] == pytest.approx(out["positions"]["X"].iloc[3] * 0.0003)
    assert fin.iloc[3] < 0                                                # negative cost = received
    gap = [t for t in times if t.normalize() != b.index[4]]               # day 4 has no funding data
    p2 = _funding_csv(tmp_path, gap, [0.0001] * len(gap))
    out2 = PortfolioEngine(ctx_with_lean()).run(b, w, spec({**cfg, "funding": {"X": {"path": str(p2)}}}, fee=0, slip=0))
    assert math.isnan(out2["returns"].iloc[4]) and np.isfinite(out2["returns"].iloc[3])


def test_funding_per_bar_window():
    idx = pd.date_range("2024-01-01", periods=2, freq="D", tz="UTC")
    ev = pd.Series([1.0, 2.0, 4.0, 8.0], index=pd.DatetimeIndex(
        ["2024-01-01 00:00", "2024-01-01 16:00", "2024-01-02 00:00", "2024-01-03 00:00"], tz="UTC"))
    np.testing.assert_allclose(xl.funding_per_bar(ev, idx, pd.Timedelta(days=1)), [3.0, 4.0])


def test_pipeline_refuses_execution_model_on_vector_engine(lab_dir):
    import yaml
    from conftest import make, new_hypothesis
    hid = new_hypothesis(lab_dir, "xm-vector", execution_model={"name": "lean"})
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal(hid)
    out = p.run(hid)
    assert out["verdict"] == "ERROR"
    assert any("execution_model needs the portfolio engine" in g["detail"] for g in out["gates"])


def test_multi_asset_pipeline_with_execution_model(lab_dir):
    import yaml
    from conftest import make
    spec = yaml.safe_load((lab_dir / "examples" / "multi-inverse-vol.yaml").read_text())
    spec["id"] = "xm-multi"
    spec.pop("validation")
    spec["execution_model"] = {"name": "lean", "order_type": "market",
                               "fees": {"crypto": {"maker_bps": 2, "taker_bps": 4}},
                               "slippage": {"model": "volume_share", "missing_volume": "fixed"},
                               "stop_loss_pct": 0.2}
    (lab_dir / "hypotheses" / "xm-multi.yaml").write_text(yaml.safe_dump(spec, sort_keys=False))
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal("xm-multi")
    from qlab.core import integrity
    assert integrity.load_sealed(lab, "xm-multi", "insample")[0]["execution_model"]["name"] == "lean"  # sealed
    out = p.run("xm-multi")
    assert out["verdict"] in ("PASS", "FAIL"), out["gates"]
