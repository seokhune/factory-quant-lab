"""paper.feed - latest public bars for paper trading, through the same data plugins.

Service ``paper_feed``. ``bars(spec, asof=None)`` returns the full aligned history up to the
latest *complete* bar (the still-forming bar is dropped), or up to ``asof`` in replay mode.
History before a session's start bar is used only to warm up signals; the paper engine never
scores or reports it. No keys are needed: only public market-data endpoints or local CSVs.
"""
import numpy as np
import pandas as pd

from qlab.core import integrity
from qlab.core import universe as uni
from qlab.core.types import Bars


class PaperFeed:
    def __init__(self, ctx):
        self.ctx = ctx

    def bars(self, spec, asof=None) -> Bars:
        u = spec["universe"]
        if uni.is_multi(u):
            bars = uni.build_panel(self.ctx, u, None, None, boundaries=[])
        else:
            src = self.ctx.lookup("data", u["source"])
            bars = src.load(list(u["symbols"]), u["timeframe"], None, None, dict(u.get("options") or {}))
        idx = bars.index
        keep = (idx + integrity.bar_length(u["timeframe"])) <= pd.Timestamp.now(tz="UTC")
        if asof is not None:
            keep &= idx <= pd.Timestamp(asof)
        return bars.take(np.asarray(keep))


def apply(ctx, config):
    ctx.provide("paper_feed", PaperFeed(ctx))
