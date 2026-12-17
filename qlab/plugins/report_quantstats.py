"""report.quantstats - optional QuantStats tear sheet next to the HTML report.

Install: ``pip install -e .[quantstats]`` (QuantStats, Apache-2.0). After every
``report.written`` event it writes ``reports/<id>/quantstats_<phase>.html`` from the run's
stored net returns. Reports are not gates: if QuantStats is missing or fails, the tear sheet is
skipped with a clear message and nothing else changes (verdicts never depend on it).
Missing returns are dropped for the tear sheet only (QuantStats cannot plot NaN); the sealed
results keep them as NaN.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Tuple

import pandas as pd

MISSING = ("quantstats is not installed (pip install -e .[quantstats]); tear sheet skipped. "
           "Reports are not gates, so the run and its verdict are unaffected.")


def write_tearsheets(lab, hid: str) -> Tuple[List[Path], str]:
    try:
        import quantstats as qs  # noqa: WPS433 - optional dependency
    except Exception:
        return [], MISSING
    written = []
    try:
        for phase in ("insample", "holdout"):
            d = lab.result_dir(hid, phase)
            f = d / "series.csv"
            if not f.exists():
                continue
            ser = pd.read_csv(f, index_col=0, parse_dates=True)
            if "return" not in ser:
                continue
            r = ser["return"].dropna()
            if not len(r):
                continue
            idx = pd.DatetimeIndex(r.index)
            r.index = idx.tz_convert(None) if idx.tz is not None else idx
            out = lab.report_path(hid).parent / f"quantstats_{phase}.html"
            out.parent.mkdir(parents=True, exist_ok=True)
            qs.reports.html(r, output=str(out), title=f"{hid} ({phase}) - hypothetical backtest, not advice")
            written.append(out)
    except Exception as exc:  # never break the report chain
        return written, f"quantstats tear sheet failed ({type(exc).__name__}: {exc}); skipped, not a gate."
    if not written:
        return [], "no stored returns for a tear sheet yet"
    return written, f"quantstats tear sheet: {', '.join(p.name for p in written)}"


class QuantStatsReporter:
    def __init__(self, ctx):
        self.ctx = ctx
        self.last_message = ""
        self.last_paths: List[Path] = []

    def on_report(self, hypothesis_id, path, **_):
        lab = getattr(self.ctx, "lab", None)
        if lab is None:
            return
        self.last_paths, self.last_message = write_tearsheets(lab, hypothesis_id)
        print(self.last_message, file=sys.stderr)


def apply(ctx, config):
    rep = QuantStatsReporter(ctx)
    ctx.provide("quantstats_reporter", rep)
    ctx.on("report.written", rep.on_report)
