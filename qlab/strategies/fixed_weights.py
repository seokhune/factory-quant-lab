"""Textbook baselines with fixed weights: ``fixed_weights`` and the classic ``sixty_forty``.

``sixty_forty`` holds ``equity_weight`` in the ``equity`` symbol and the rest in ``bond``
(defaults SPY / TLT, 60 / 40). ``fixed_weights`` takes ``weights: {SYMBOL: w, ...}``.
A weight is NaN (no position) until the asset is a point-in-time member with a price;
the remaining weights are NOT scaled up, the unallocated part stays in cash.
Examples only, not investment advice.
"""
import pandas as pd

from qlab.core.universe import investable
from qlab.strategies.base import Strategy, strategy


def _fixed(bars, weights):
    ok = investable(bars) if bars.is_multi else bars.close.notna()
    out = pd.DataFrame(float("nan"), index=bars.index, columns=bars.symbols)
    for sym, w in weights.items():
        if sym not in out.columns:
            raise ValueError(f"weight given for {sym}, which is not in the universe")
        out[sym] = pd.Series(float(w), index=bars.index).where(ok[sym])
    return out


@strategy("fixed_weights")
class FixedWeights(Strategy):
    defaults = {"weights": {}}

    def target_weights(self, bars):
        return _fixed(bars, dict(self.params["weights"]))


@strategy("sixty_forty")
class SixtyForty(Strategy):
    defaults = {"equity": "SPY", "bond": "TLT", "equity_weight": 0.6}

    def target_weights(self, bars):
        ew = float(self.params["equity_weight"])
        return _fixed(bars, {self.params["equity"]: ew, self.params["bond"]: 1.0 - ew})
