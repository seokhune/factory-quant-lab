import math

import numpy as np
import pandas as pd
import pytest

from qlab.core import integrity
from qlab.core.types import Bars
from qlab.plugins.engine_vector import VectorEngine
from qlab.plugins.metrics_core import METRICS
from qlab.plugins.data_csv import CsvSource
from qlab.strategies.base import Strategy, strategy
from qlab.strategies.sma_cross import SmaCross


def _bars(opens, closes=None):
    idx = pd.date_range("2020-01-01", periods=len(opens), freq="D", tz="UTC")
    o = pd.DataFrame({"X": opens}, index=idx, dtype=float)
    c = pd.DataFrame({"X": closes if closes is not None else opens}, index=idx, dtype=float)
    return Bars({"open": o, "high": c, "low": c, "close": c, "volume": c}, "1d", 365)


def test_next_bar_execution_and_costs():
    b = _bars([100, 110, 121, 133.1])
    w = pd.DataFrame({"X": [1.0, 1.0, 1.0, 1.0]}, index=b.index)
    out = VectorEngine().run(b, w, {"fee_bps": 10, "slippage_bps": 0})
    r = out["returns"]
    # bar0: weight decided at close of bar0 is not yet held -> 0 return
    assert r.iloc[0] == 0.0
    # bar1: enter at open of bar1, hold to open of bar2 (+10%) minus 10 bps entry
    assert math.isclose(r.iloc[1], 0.10 - 0.001)
    assert len(r) == 3  # last bar has no next open


def test_missing_price_stays_nan_not_zero():
    b = _bars([100, 110, np.nan, 121, 125])
    w = pd.DataFrame({"X": 1.0}, index=b.index)
    r = VectorEngine().run(b, w, {"fee_bps": 0, "slippage_bps": 0})["returns"]
    assert r.isna().sum() >= 1
    assert not (r.isna() & (r == 0)).any()
    c = {"periods_per_year": 365, "positions": w, "trades": pd.DataFrame(columns=["kind"]), "turnover": None}
    assert METRICS["n_missing"](r, c) >= 1


def test_undefined_metric_is_none():
    r = pd.Series([0.0, 0.0, 0.0])
    c = {"periods_per_year": 365, "positions": pd.DataFrame(), "trades": pd.DataFrame(columns=["kind"])}
    assert METRICS["sharpe"](r, c) is None
    assert METRICS["sortino"](r, c) is None
    assert integrity.clean_nan({"a": float("nan"), "b": [1.0, float("inf")]}) == {"a": None, "b": [1.0, None]}


def test_csv_loader_keeps_nan(tmp_path):
    p = tmp_path / "X_1d.csv"
    p.write_text("timestamp,open,high,low,close,volume\n2020-01-01,1,1,1,1,1\n2020-01-02,,2,2,,2\n2020-01-03,3,3,3,3,3\n")
    bars = CsvSource(tmp_path).load(["X"], "1d", None, None, {"path": "{symbol}_{timeframe}.csv"})
    assert math.isnan(bars.close["X"].iloc[1]) and math.isnan(bars.open["X"].iloc[1])


def test_lookahead_blocked():
    rng = np.random.default_rng(0)
    px = 100 * np.cumprod(1 + rng.normal(0, 0.01, 300))
    b = _bars(px)

    class Peek(Strategy):
        name = "peek"
        defaults = {}

        def target_weights(self, bars):
            nxt = bars.close.shift(-1)  # tomorrow's close: lookahead
            return (nxt > bars.close).astype(float)

    with pytest.raises(integrity.LookaheadError):
        integrity.causality_probe(Peek(), b)
    integrity.causality_probe(SmaCross(fast=5, slow=20), b)  # causal strategy passes


def test_full_sample_normalisation_blocked():
    rng = np.random.default_rng(1)
    b = _bars(100 * np.cumprod(1 + rng.normal(0, 0.01, 300)))

    class Zscore(Strategy):
        name = "z"
        defaults = {}

        def target_weights(self, bars):
            c = bars.close
            return ((c - c.mean()) / c.std() > 0).astype(float)  # uses the whole sample

    with pytest.raises(integrity.LookaheadError):
        integrity.causality_probe(Zscore(), b)


def test_gross_exposure_limit():
    b = _bars(np.linspace(100, 200, 100))

    class Lev(Strategy):
        name = "lev"
        defaults = {}

        def target_weights(self, bars):
            return bars.close * 0 + 3.0

    with pytest.raises(integrity.LookaheadError):
        integrity.causality_probe(Lev(), b, max_gross=1.0)


def test_multi_asset_alignment_no_ffill():
    idx1 = pd.date_range("2020-01-01", periods=5, freq="D", tz="UTC")
    idx2 = idx1.delete(2)
    a = pd.DataFrame({f: range(1, 6) for f in ("open", "high", "low", "close", "volume")}, index=idx1, dtype=float)
    bdf = pd.DataFrame({f: range(1, 5) for f in ("open", "high", "low", "close", "volume")}, index=idx2, dtype=float)
    bars = Bars.from_symbol_frames({"A": a, "B": bdf})
    assert bars.symbols == ["A", "B"] and len(bars.index) == 5
    assert math.isnan(bars.close["B"].iloc[2])
