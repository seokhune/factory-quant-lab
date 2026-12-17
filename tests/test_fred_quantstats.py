"""data.fred (mocked network, PIT lag + warning) and the optional report.quantstats plugin."""
import sys
import types

import numpy as np
import pandas as pd
import pytest

from qlab.plugins import data_fred, report_quantstats

CSV = "observation_date,DGS10\n2024-01-01,\n2024-01-02,3.95\n2024-01-03,.\n2024-01-04,3.99\n"


@pytest.fixture
def fred_net(monkeypatch):
    calls = []

    def fake(url, timeout=60):
        calls.append(url)
        return CSV.encode()

    monkeypatch.setattr(data_fred, "http_get", fake)
    return calls


def test_fred_parse_missing_stays_nan_and_cache(tmp_path, fred_net):
    src = data_fred.FredSource(tmp_path, {})
    df = src.load_symbol("DGS10", "1d", None, None, {})
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert np.isnan(df["close"].iloc[0]) and np.isnan(df["close"].iloc[2])   # empty and "." -> NaN
    assert df["close"].iloc[1] == 3.95 and df["volume"].isna().all()
    assert df.attrs["pit_warning"] == data_fred.PIT_WARNING
    assert fred_net == ["https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10"]
    src.load_symbol("DGS10", "1d", None, None, {})
    assert len(fred_net) == 1 and (tmp_path / "data" / "cache" / "fred" / "DGS10.csv").exists()
    src.load_symbol("DGS10", "1d", None, None, {"refresh": True})
    assert len(fred_net) == 2


def test_fred_publication_lag_shifts_visibility(tmp_path, fred_net):
    src = data_fred.FredSource(tmp_path, {"cache": False})
    df = src.load_symbol("DGS10", "1d", None, "2024-01-04", {"publication_lag_days": 2})
    # the 2024-01-02 observation only becomes visible on 2024-01-04
    assert df.index[0] == pd.Timestamp("2024-01-03", tz="UTC")
    assert df.loc[pd.Timestamp("2024-01-04", tz="UTC"), "close"] == 3.95
    assert df.attrs["publication_lag_days"] == 2
    with pytest.raises(ValueError, match="look-ahead"):
        src.load_symbol("DGS10", "1d", None, None, {"publication_lag_days": -1})


def test_fred_registered_and_report_warns(lab_dir, fred_net, monkeypatch):
    from conftest import make
    lab, ctx = make(lab_dir)
    assert "fred" in ctx.registry("data")
    rep = ctx.get("reporter")
    html = rep._data_warnings({"universe": {"source": "fred", "symbols": ["DGS10"],
                                            "options": {"publication_lag_days": 1}}})
    assert "latest revised values" in html and "publication_lag_days=1" in html
    assert rep._data_warnings({"universe": {"source": "csv", "symbols": ["BTCUSDT"]}}) == ""


def _run_example(lab_dir):
    from conftest import make
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal("btc-sma-50-200")
    p.run("btc-sma-50-200")
    return lab, ctx


def test_quantstats_missing_is_a_clear_skip(lab_dir, monkeypatch):
    lab, _ = _run_example(lab_dir)
    monkeypatch.setitem(sys.modules, "quantstats", None)          # import fails as if not installed
    paths, msg = report_quantstats.write_tearsheets(lab, "btc-sma-50-200")
    assert paths == [] and "not installed" in msg and "not gates" in msg


def test_quantstats_tearsheet_written_with_fake_module(lab_dir, monkeypatch, capsys):
    lab, ctx = _run_example(lab_dir)
    seen = {}

    def html(returns, output=None, title=None, **kw):
        seen["n"], seen["nan"], seen["tz"] = len(returns), int(returns.isna().sum()), returns.index.tz
        with open(output, "w", encoding="utf-8") as f:
            f.write("<html>tear sheet</html>")

    fake = types.ModuleType("quantstats")
    fake.reports = types.SimpleNamespace(html=html)
    monkeypatch.setitem(sys.modules, "quantstats", fake)
    ctx.mount("report.quantstats", report_quantstats, {})
    ctx.get("pipeline").report("btc-sma-50-200")
    out = lab_dir / "reports" / "btc-sma-50-200" / "quantstats_insample.html"
    assert out.exists() and seen["n"] > 100 and seen["nan"] == 0 and seen["tz"] is None
    assert "quantstats_insample.html" in capsys.readouterr().err

    def boom(*a, **k):
        raise RuntimeError("plot backend")

    fake.reports.html = boom
    paths, msg = report_quantstats.write_tearsheets(lab, "btc-sma-50-200")
    assert paths == [] and "failed" in msg and "not a gate" in msg
