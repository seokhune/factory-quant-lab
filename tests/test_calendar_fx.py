import math

import numpy as np
import pandas as pd
import pytest

from qlab.core import align
from qlab.plugins.calendar_builtin import CALENDARS, nyse_holidays


def test_nyse_holiday_rules():
    from datetime import date
    h23, h24, h22, h21 = nyse_holidays(2023), nyse_holidays(2024), nyse_holidays(2022), nyse_holidays(2021)
    assert date(2024, 3, 29) in h24            # Good Friday
    assert date(2023, 6, 19) in h23            # Juneteenth
    assert date(2021, 6, 18) not in h21        # Juneteenth only from 2022
    assert date(2021, 12, 24) in h21           # Christmas (Sat) observed Friday
    assert date(2021, 12, 31) not in h21       # New Year on Saturday is not observed on Friday
    assert date(2022, 1, 17) in h22            # MLK
    s = CALENDARS["nyse"].sessions("2012-10-26", "2012-11-01")
    assert pd.Timestamp("2012-10-29") not in s and pd.Timestamp("2012-10-31") in s   # Sandy


def test_crypto_and_fx_calendars():
    s = CALENDARS["crypto_24_7"].sessions("2024-01-01", "2024-01-07")
    assert len(s) == 7
    f = CALENDARS["fx_24_5"].sessions("2023-12-22", "2024-01-03")
    assert pd.Timestamp("2023-12-25") not in f and pd.Timestamp("2024-01-01") not in f
    assert pd.Timestamp("2023-12-30") not in f            # weekend


def _series(dates, vals):
    return pd.Series(vals, index=pd.to_datetime(dates), dtype=float)


def test_asof_closed_day_is_stale_missing_stays_nan():
    grid = pd.bdate_range("2023-07-03", "2023-07-07")     # Mon..Fri, 4 July is an NYSE holiday
    sess = CALENDARS["nyse"].sessions(grid[0], grid[-1])
    # 6 July bar is missing although NYSE was open
    s = _series(["2023-07-03", "2023-07-05", "2023-07-07"], [100, 101, 103])
    v, stale, missing, session = align.asof_align(s, grid, sess, max_stale_bars=5)
    assert v["2023-07-04"] == 100 and stale["2023-07-04"]          # closed -> carried, marked stale
    assert math.isnan(v["2023-07-06"]) and missing["2023-07-06"]   # expected bar absent -> NaN
    assert not stale["2023-07-06"]
    assert not session["2023-07-04"] and session["2023-07-06"]


def test_asof_never_uses_a_later_bar_and_respects_stale_limit():
    grid = pd.date_range("2024-01-01", "2024-01-10", freq="D")
    s = _series(["2024-01-01", "2024-01-09"], [1.0, 9.0])
    v, stale, missing, _ = align.asof_align(s, grid, sessions=pd.DatetimeIndex([]), max_stale_bars=3)
    assert v["2024-01-04"] == 1.0                       # 3 bars old: still allowed
    assert math.isnan(v["2024-01-05"])                  # 4 bars old: NaN, not filled
    assert (v.loc[:"2024-01-08"].dropna() == 1.0).all()  # 9.0 (dated later) never leaks backwards
    assert not (v == 0).any()


def test_no_carry_across_boundary():
    grid = pd.date_range("2023-12-28", "2024-01-03", freq="D")
    s = _series(["2023-12-29"], [5.0])
    v, stale, _, _ = align.asof_align(s, grid, sessions=pd.DatetimeIndex([]), max_stale_bars=10,
                                      boundaries=[pd.Timestamp("2024-01-01")], boundary_ffill_limit=0)
    assert v["2023-12-31"] == 5.0
    assert v.loc["2024-01-01":].isna().all()
    v1, _, _, _ = align.asof_align(s, grid, sessions=pd.DatetimeIndex([]), max_stale_bars=10,
                                   boundaries=[pd.Timestamp("2024-01-01")], boundary_ffill_limit=1)
    assert v1["2024-01-01"] == 5.0 and math.isnan(v1["2024-01-02"])


def test_grid_policies():
    cals = dict(CALENDARS)
    assert len(align.make_grid({"grid": "business_days"}, "2024-01-01", "2024-01-07", cals)) == 5
    assert len(align.make_grid({"grid": "all_days"}, "2024-01-01", "2024-01-07", cals)) == 7
    nyse = align.make_grid({"grid": "calendar:nyse"}, "2024-01-01", "2024-01-07", cals)
    assert pd.Timestamp("2024-01-01") not in nyse
    with pytest.raises(ValueError):
        align.make_grid({"grid": "calendar:nope"}, "2024-01-01", "2024-01-07", cals)


def test_fx_conversion_point_in_time():
    idx = pd.bdate_range("2024-01-01", periods=4)
    px = pd.DataFrame({"EU": [100.0, 100.0, 100.0, 100.0], "US": [10.0, 11.0, 12.0, 13.0]}, index=idx)
    rate = pd.Series([1.10, 1.20, np.nan, 1.30], index=idx)      # USD per EUR
    out = align.convert_to_base(px, {"EU": "EUR", "US": "USD"}, "USD", {"EUR": rate})
    assert out["EU"].iloc[0] == pytest.approx(110.0) and out["EU"].iloc[1] == pytest.approx(120.0)
    assert math.isnan(out["EU"].iloc[2])                         # missing rate -> NaN, not filled
    assert (out["US"] == px["US"]).all()                         # base currency untouched
    lag = align.convert_to_base(px, {"EU": "EUR"}, "USD", {"EUR": rate}, lag_bars=1)
    assert math.isnan(lag["EU"].iloc[0])                          # no rate known before row 0
    assert lag["EU"].iloc[1] == pytest.approx(110.0)              # row 1 uses row 0's rate only
    inv = align.fx_rate_series(pd.Series([150.0, 0.0]), invert=True)   # USDJPY -> USD per JPY
    assert inv.iloc[0] == pytest.approx(1 / 150.0) and math.isnan(inv.iloc[1])
    with pytest.raises(ValueError):
        align.convert_to_base(px, {"EU": "GBP"}, "USD", {"EUR": rate})


def test_fx_rate_dated_later_is_not_used_in_panel():
    """End to end through build_panel: an FX rate printed only after a date cannot convert it."""
    from qlab.core.universe import build_panel
    from qlab.plugins.calendar_builtin import CALENDARS as C

    class Ctx:
        lab = None

        def registry(self, kind):
            return dict(C) if kind == "calendar" else {}

    days = pd.bdate_range("2024-01-01", periods=5)
    asset = pd.DataFrame({f: [100.0] * 5 for f in ("open", "high", "low", "close")}, index=days)
    asset["volume"] = 1.0
    fx = pd.DataFrame({f: [np.nan, np.nan, 1.2, 1.2, 1.2] for f in ("open", "high", "low", "close")}, index=days)
    fx["volume"] = np.nan
    u = {"timeframe": "1d", "base_currency": "USD", "calendar_policy": {"grid": "business_days"},
         "assets": [{"symbol": "EUX", "source": "x", "asset_class": "index", "currency": "EUR", "calendar": "weekdays"}],
         "fx": {"EUR": {"symbol": "EURUSD", "source": "x", "calendar": "fx_24_5"}},
         "survivorship": {"static": "test"}}
    bars = build_panel(Ctx(), u, None, None, raw={"EUX": asset, "fx:EUR": fx})
    c = bars.close["EUX"]
    assert c.iloc[:2].isna().all()                 # no rate yet -> NaN (never a future rate)
    assert c.iloc[2] == pytest.approx(120.0)
