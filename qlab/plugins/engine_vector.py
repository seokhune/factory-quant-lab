"""engine.vector - vectorised pandas/numpy backtest engine.

Timing (no lookahead): the weight computed at the close of bar t-1 is traded
at the OPEN of bar t and held until the open of bar t+1. So the return of bar
t is open[t+1] / open[t] - 1. The final bar has no next open and is dropped.

Costs: (fee_bps + slippage_bps) / 1e4 per unit of turnover, charged on every
weight change. Missing prices while a position is open give a NaN return
(never 0); a flat book earns exactly 0.
"""
import numpy as np
import pandas as pd


class VectorEngine:
    name = "vector"

    def run(self, bars, weights, costs):
        open_ = bars.open
        asset_ret = open_.shift(-1) / open_ - 1.0
        target = weights.reindex(index=open_.index, columns=open_.columns)
        held = target.fillna(0.0)          # NaN weight = no signal = flat (documented policy)
        pos = held.shift(1).fillna(0.0)    # decided at close t-1, executed at open t
        contrib = pos * asset_ret
        contrib = contrib.mask(pos == 0, 0.0)   # flat legs earn 0; open legs keep NaN if price missing
        gross = contrib.sum(axis=1, skipna=False)
        turnover = (pos - pos.shift(1).fillna(0.0)).abs().sum(axis=1)
        rate = (float(costs.get("fee_bps", 0)) + float(costs.get("slippage_bps", 0))) / 1e4
        net = gross - rate * turnover
        net = net.iloc[:-1]                 # last bar: no next open
        pos = pos.iloc[:-1]
        trades = self._trades(pos, open_.iloc[:-1], float(costs.get("slippage_bps", 0)) / 1e4)
        return {"returns": net, "positions": pos, "turnover": turnover.iloc[:-1], "trades": trades}

    @staticmethod
    def _trades(pos, open_, slip):
        rows = []
        for sym in pos.columns:
            p = pos[sym].to_numpy()
            prev = np.concatenate([[0.0], p[:-1]])
            for i in np.nonzero(p != prev)[0]:
                t = pos.index[i]
                if prev[i] == 0 and p[i] != 0:
                    kind = "entry"
                elif p[i] == 0:
                    kind = "exit"
                else:
                    kind = "resize"
                side = "buy" if p[i] > prev[i] else "sell"
                px = open_[sym].iloc[i]
                fill = px * (1 + slip) if side == "buy" else px * (1 - slip)
                rows.append({"time": t, "symbol": sym, "kind": kind, "side": side,
                             "from_weight": prev[i], "to_weight": p[i], "price": fill})
        return pd.DataFrame(rows, columns=["time", "symbol", "kind", "side", "from_weight",
                                           "to_weight", "price"])


def apply(ctx, config):
    ctx.provide("engine", VectorEngine())
