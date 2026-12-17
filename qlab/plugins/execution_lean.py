"""execution.lean - optional execution realism for the portfolio engine (registry "execution_model").

Portions of this file are a Python port of rules from QuantConnect LEAN
(https://github.com/QuantConnect/Lean), Copyright 2014 QuantConnect Corporation,
licensed under the Apache License, Version 2.0 (qlab/vendor/LEAN-LICENSE.txt).
Ported rules and their sources (LEAN master, read 2026-12-17):
  * Common/Orders/Fills/EquityFillModel.cs - StopMarketFill (gap -> fill at open), LimitFill
    (fills only when the bar trades through the limit; favourable gap -> fill at open)
  * Common/Orders/Slippage/VolumeShareSlippageModel.cs - slippage = min(qty/volume, limit)^2 * impact
  * Common/Orders/Fees/BinanceFeeModel.cs, BinanceFuturesFeeModel.cs - maker fee for resting limit
    orders, taker fee otherwise; tier-1 rates used as documented defaults
Changes from LEAN: rewritten for a weights-based daily engine (fractions of equity instead of
order objects), fees in basis points per asset class, the volume-share price impact applied as
a fraction of the reference price, funding added (not part of the files above).

Nothing changes unless a hypothesis opts in with a top-level ``execution_model`` section
(sealed with the rest of the spec) and the portfolio engine is used::

    execution_model:
      name: lean
      order_type: market            # market (taker) | limit (resting, maker fee when filled)
      limit_offset_bps: 0           # buy limit = decision close * (1 - offset), sell = * (1 + offset)
      fees:                         # bps of traded notional per asset class; other classes use cost_models fee_bps
        crypto:  {maker_bps: 10, taker_bps: 10}   # LEAN BinanceFeeModel tier 1
        futures: {maker_bps: 2,  taker_bps: 4}    # LEAN BinanceFuturesFeeModel tier 1 (USDT)
      slippage: {model: volume_share, price_impact: 0.1, volume_limit: 0.025, missing_volume: error}
      stop_loss_pct: null           # protective stop per position, fraction from the entry fill
      funding:                      # perpetual funding on held positions (rate per event, signed)
        BTCUSDT: {source: binance_vision}           # or {path: data/funding/BTCUSDT.csv}

Rules
* Every fill changes the weight at the engine's mark price M (close for ``next_close``, open
  for ``next_open``); the difference to the actual fill price P is charged as
  ``d * (P / M - 1)`` plus ``|d| * fee``. A limit filled better than M therefore earns it back.
* Market orders fill at M +/- slippage (taker fee). ``slippage.model: fixed`` uses the sealed
  ``cost_models`` slippage_bps; ``volume_share`` uses LEAN's rule on the bar's volume
  (bar t for next_close, bar t-1 for next_open: never a volume not yet known). Missing or zero
  volume raises (``missing_volume: error``, default) or falls back to ``fixed``.
* Limit orders are priced at the decision close; a buy fills on a later bar only if its low is
  strictly below the limit (sell: high strictly above), at the limit or at the open after a
  favourable gap. Unfilled orders stay pending until filled or replaced by the next decision.
* Stops: a long is sold when a bar's low <= entry * (1 - stop_loss_pct), at the stop or at the
  open if the bar gapped below it (worse of open/stop), minus slippage; shorts mirror it. The
  asset then stays flat until the next rebalance decision (its pending order is cancelled).
* Funding: events in [bar open, next bar open) are charged to the weights held in that bar,
  ``cost = weight * sum(rates)`` (longs pay positive rates, shorts receive). A bar where a
  funded position is held and no funding event exists is missing: its return is NaN.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

import numpy as np
import pandas as pd

KEYS = {"name", "order_type", "limit_offset_bps", "fees", "slippage", "stop_loss_pct", "funding"}
SLIP_KEYS = {"model", "price_impact", "volume_limit", "missing_volume"}

# LEAN tier-1 defaults (BinanceFeeModel.MakerTier1Fee/TakerTier1Fee and
# BinanceFuturesFeeModel.MakerTier1USDTFee/TakerTier1USDTFee), in bps. Documentation only:
# fees are taken from the sealed spec, never from here.
LEAN_BINANCE_SPOT_BPS = {"maker_bps": 10.0, "taker_bps": 10.0}
LEAN_BINANCE_USDM_BPS = {"maker_bps": 2.0, "taker_bps": 4.0}


# -- pure fill rules (LEAN port) -----------------------------------------------------------------
def volume_share_slippage(qty: float, volume: float, price_impact: float = 0.1,
                          volume_limit: float = 0.025) -> float:
    """Fractional slippage (LEAN VolumeShareSlippageModel): min(|qty|/volume, limit)^2 * impact."""
    if not (np.isfinite(volume) and volume > 0) or not np.isfinite(qty):
        return float("nan")
    share = min(abs(qty) / volume, volume_limit)
    return share * share * price_impact


def stop_market_fill(side: str, stop: float, bar_open: float, bar_high: float, bar_low: float,
                     slip: float = 0.0) -> Optional[float]:
    """LEAN EquityFillModel.StopMarketFill on one bar; ``slip`` is an absolute price amount."""
    if side == "sell":
        if bar_low <= stop:
            return (bar_open if bar_open <= stop else stop) - slip      # unfavourable gap -> open
        return None
    if bar_high >= stop:
        return (bar_open if bar_open >= stop else stop) + slip
    return None


def limit_fill(side: str, limit: float, bar_open: float, bar_high: float, bar_low: float) -> Optional[float]:
    """LEAN EquityFillModel.LimitFill on one bar: must trade through (strictly) the limit."""
    if side == "buy":
        if bar_low < limit:
            return bar_open if bar_open < limit else limit                # favourable gap -> open
        return None
    if bar_high > limit:
        return bar_open if bar_open > limit else limit
    return None


def maker_or_taker(order_type: str, post_only_or_resting: bool = True) -> str:
    """LEAN BinanceFeeModel.GetFee: maker only for a non-marketable (resting) limit order."""
    return "maker" if order_type == "limit" and post_only_or_resting else "taker"


# -- funding -------------------------------------------------------------------------------------
def read_funding_csv(path: Path) -> pd.Series:
    df = pd.read_csv(path)
    tcol = next((c for c in ("calc_time", "fundingTime", "funding_time", "time", "timestamp") if c in df), None)
    rcol = next((c for c in ("last_funding_rate", "fundingRate", "funding_rate", "rate") if c in df), None)
    if tcol is None or rcol is None:
        raise ValueError(f"funding CSV {Path(path).name} needs a time column and a rate column")
    t = df[tcol]
    idx = pd.to_datetime(t, unit="ms", utc=True) if pd.api.types.is_numeric_dtype(t) else pd.to_datetime(t, utc=True)
    return pd.Series(pd.to_numeric(df[rcol], errors="coerce").to_numpy(), index=pd.DatetimeIndex(idx)).sort_index()


def funding_per_bar(events: pd.Series, index: pd.DatetimeIndex, bar_len: pd.Timedelta) -> np.ndarray:
    """Sum of funding rates with time in [index[t], index[t+1]); NaN where a bar has no event."""
    ev = events.dropna().sort_index()
    starts = index
    ends = index[1:].append(pd.DatetimeIndex([index[-1] + bar_len])) if len(index) else index
    out = np.full(len(index), np.nan)
    if not len(ev) or not len(index):
        return out
    t = ev.index.asi8
    v = np.cumsum(np.concatenate([[0.0], ev.to_numpy(float)]))
    lo = np.searchsorted(t, starts.asi8, side="left")
    hi = np.searchsorted(t, ends.asi8, side="left")
    has = hi > lo
    out[has] = v[hi[has]] - v[lo[has]]
    return out


class ExecutionModel:
    """Per-run state; built by the engine from the sealed ``execution_model`` section."""

    def __init__(self, cfg: dict, bars, syms, classes, fee_fallback, slip_fallback, execution, capital,
                 funding_events: Dict[str, pd.Series]):
        self.cfg = cfg
        self.order_type = cfg.get("order_type", "market")
        self.offset = float(cfg.get("limit_offset_bps") or 0.0) / 1e4
        fees = cfg.get("fees") or {}
        self.maker = np.array([float((fees.get(ac) or {}).get("maker_bps", fee_fallback[i] * 1e4)) for i, ac in
                               enumerate(classes)]) / 1e4
        self.taker = np.array([float((fees.get(ac) or {}).get("taker_bps", fee_fallback[i] * 1e4)) for i, ac in
                               enumerate(classes)]) / 1e4
        sl = dict(cfg.get("slippage") or {"model": "fixed"})
        self.slip_model = sl.get("model", "fixed")
        self.impact = float(sl.get("price_impact", 0.1))
        self.vlimit = float(sl.get("volume_limit", 0.025))
        self.missing_volume = sl.get("missing_volume", "error")
        self.slip_fixed = np.asarray(slip_fallback, float)
        self.stop_pct = cfg.get("stop_loss_pct")
        self.execution = execution
        self.capital = float(capital)
        idx = bars.index
        pick = lambda f: np.array(bars.field(f).reindex(columns=syms).to_numpy(float), copy=True)
        self.open, self.high, self.low = pick("open"), pick("high"), pick("low")
        self.volume = pick("volume")
        self.syms = list(syms)
        N = len(syms)
        self.limit_ref = np.full(N, np.nan)
        self.entry = np.full(N, np.nan)
        bar_len = pd.Timedelta(days=1) if bars.timeframe == "1d" else pd.Timedelta(bars.timeframe)
        self.funding = np.zeros((len(idx), N))
        self.funded = np.zeros(N, bool)
        for s, ev in funding_events.items():
            i = self.syms.index(s)
            self.funding[:, i] = funding_per_bar(ev, idx, bar_len)
            self.funded[i] = True

    # slippage as a fraction of the reference price for market/stop fills
    def _slip(self, t, i, d_weight, price, equity) -> float:
        if self.slip_model != "volume_share":
            return float(self.slip_fixed[i])
        vt = t if self.execution == "next_close" else t - 1
        vol = self.volume[vt, i] if vt >= 0 else np.nan
        qty = abs(d_weight) * equity * self.capital / price if price and np.isfinite(price) else np.nan
        s = volume_share_slippage(qty, vol, self.impact, self.vlimit)
        if np.isfinite(s):
            return s
        if self.missing_volume == "fixed":
            return float(self.slip_fixed[i])
        raise ValueError(f"volume-share slippage: {self.syms[i]} has no usable volume on bar {vt} "
                         "(set slippage.missing_volume: fixed to fall back to cost_models slippage_bps)")

    def on_decision(self, close_row):
        self.limit_ref = np.array(close_row, float, copy=True)

    def fills(self, t, d, mark, active, equity):
        """-> filled mask, fill prices, fee rates for weight changes ``d`` at bar t."""
        N = len(d)
        filled = np.zeros(N, bool)
        px = np.full(N, np.nan)
        fee = np.zeros(N)
        for i in np.nonzero(active)[0]:
            side = "buy" if d[i] > 0 else "sell"
            if self.order_type == "limit":
                ref = self.limit_ref[i]
                if not np.isfinite(ref):
                    continue
                lim = ref * (1 - self.offset) if side == "buy" else ref * (1 + self.offset)
                p = limit_fill(side, lim, self.open[t, i], self.high[t, i], self.low[t, i])
                if p is None or not np.isfinite(p):
                    continue
                filled[i], px[i], fee[i] = True, p, self.maker[i]
            else:
                if not np.isfinite(mark[i]):
                    continue
                s = self._slip(t, i, d[i], mark[i], equity)
                filled[i] = True
                px[i] = mark[i] * (1 + s) if side == "buy" else mark[i] * (1 - s)
                fee[i] = self.taker[i]
        return filled, px, fee

    def note_fills(self, w_old, w_new, px):
        for i in range(len(w_old)):
            if abs(w_new[i]) < 1e-12:
                self.entry[i] = np.nan
            elif abs(w_old[i]) < 1e-12 or np.sign(w_old[i]) != np.sign(w_new[i]):
                self.entry[i] = px[i]

    def stops(self, t, w, tradable_row, equity):
        """-> list of (i, fill price, fee rate) for protective stops hit on bar t."""
        out = []
        if not self.stop_pct:
            return out
        k = float(self.stop_pct)
        for i in np.nonzero(np.abs(w) > 1e-12)[0]:
            e = self.entry[i]
            if not (tradable_row[i] and np.isfinite(e)):
                continue
            o, h, lo = self.open[t, i], self.high[t, i], self.low[t, i]
            if w[i] > 0:
                stop, side = e * (1 - k), "sell"
            else:
                stop, side = e * (1 + k), "buy"
            p0 = stop_market_fill(side, stop, o, h, lo, 0.0)
            if p0 is None or not np.isfinite(p0):
                continue
            s = self._slip(t, i, w[i], p0, equity)
            p = p0 * (1 - s) if side == "sell" else p0 * (1 + s)
            out.append((i, p, self.taker[i]))
        return out

    def funding_cost(self, t, held_row):
        """-> per-asset funding cost (fraction of equity), and whether a held funded leg lacks data."""
        rate = self.funding[t]
        held = self.funded & (np.abs(held_row) > 1e-12)
        missing = bool((held & ~np.isfinite(rate)).any())
        cost = np.where(held & np.isfinite(rate), held_row * np.where(np.isfinite(rate), rate, 0.0), 0.0)
        return cost, missing


def validate(cfg: dict) -> list:
    errs = []
    if not isinstance(cfg, dict):
        return ["execution_model must be a mapping"]
    bad = set(cfg) - KEYS
    if bad:
        errs.append(f"unknown execution_model keys: {sorted(bad)}")
    if cfg.get("order_type", "market") not in ("market", "limit"):
        errs.append("execution_model.order_type must be market or limit")
    try:
        if float(cfg.get("limit_offset_bps") or 0) < 0:
            errs.append("execution_model.limit_offset_bps must be >= 0 (a resting, non-marketable limit)")
    except (TypeError, ValueError):
        errs.append("execution_model.limit_offset_bps must be a number")
    for ac, f in (cfg.get("fees") or {}).items():
        if not isinstance(f, dict) or set(f) - {"maker_bps", "taker_bps"}:
            errs.append(f"execution_model.fees.{ac} takes maker_bps and taker_bps")
            continue
        for k, v in f.items():
            if not isinstance(v, (int, float)) or v < 0:
                errs.append(f"execution_model.fees.{ac}.{k} must be >= 0 (rebates are not modelled)")
    sl = cfg.get("slippage") or {}
    if set(sl) - SLIP_KEYS:
        errs.append(f"unknown execution_model.slippage keys: {sorted(set(sl) - SLIP_KEYS)}")
    if sl.get("model", "fixed") not in ("fixed", "volume_share"):
        errs.append("execution_model.slippage.model must be fixed or volume_share")
    if sl.get("missing_volume", "error") not in ("error", "fixed"):
        errs.append("execution_model.slippage.missing_volume must be error or fixed")
    for k in ("price_impact", "volume_limit"):
        if k in sl and not (isinstance(sl[k], (int, float)) and sl[k] > 0):
            errs.append(f"execution_model.slippage.{k} must be > 0")
    sp = cfg.get("stop_loss_pct")
    if sp is not None and not (isinstance(sp, (int, float)) and 0 < sp < 1):
        errs.append("execution_model.stop_loss_pct must be null or between 0 and 1")
    for s, f in (cfg.get("funding") or {}).items():
        if not isinstance(f, dict) or not (bool(f.get("source")) ^ bool(f.get("path"))):
            errs.append(f"execution_model.funding.{s} needs exactly one of source or path")
    return errs


class LeanExecutionFactory:
    name = "lean"

    def __init__(self, ctx=None):
        self.ctx = ctx

    def _funding(self, cfg, syms, bars) -> Dict[str, pd.Series]:
        out = {}
        if not len(bars.index):
            return out
        bar_len = pd.Timedelta(days=1) if bars.timeframe == "1d" else pd.Timedelta(bars.timeframe)
        lo, hi = bars.index[0], bars.index[-1] + bar_len - pd.Timedelta(milliseconds=1)
        for s, f in (cfg.get("funding") or {}).items():
            if s not in syms:
                raise ValueError(f"execution_model.funding.{s}: not an asset of the universe")
            if f.get("path"):
                root = getattr(self.ctx, "lab", None)
                p = root.resolve(f["path"]) if root is not None else Path(f["path"])
                ev = read_funding_csv(p)
            else:
                if self.ctx is None:
                    raise RuntimeError("funding from a data source needs the plugin context")
                src = self.ctx.lookup("data", f["source"])
                if not hasattr(src, "load_funding"):
                    raise ValueError(f"data source '{f['source']}' has no funding rates")
                ev = src.load_funding(f.get("symbol", s), lo, hi)
            # never read past the last loaded bar (holdout and still-forming bars stay unseen)
            out[s] = ev[(ev.index >= lo) & (ev.index <= hi)]
        return out

    def build(self, cfg, bars, syms, classes, fee, slip, execution, capital):
        errs = validate(cfg)
        if errs:
            raise ValueError("; ".join(errs))
        return ExecutionModel(cfg, bars, syms, classes, fee, slip, execution, capital,
                              self._funding(cfg, syms, bars))


def apply(ctx, config):
    ctx.register("execution_model", "lean", LeanExecutionFactory(ctx))
