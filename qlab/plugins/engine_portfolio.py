"""engine.portfolio - weights-based multi-asset backtest (service "portfolio_engine").

Inputs: a multi-asset ``Bars`` panel (prices already in the base currency, with session /
stale / member masks), the strategy's target weights and the sealed spec (``portfolio`` and
``cost_models`` sections).

Timing (no lookahead)
* ``next_close`` (default): targets decided at the close of bar t-1 are traded at the close
  of bar t. Bar t is earned with the weights held since the close of t-1.
* ``next_open`` (single shared calendar only): decided at close t-1, traded at the open of t;
  the overnight gap is earned with the old weights, the session with the new ones.

Accounting per bar (fractions of equity, cash = 1 - sum(w)):
  R = sum_i w_i r_i + cash * cash_rate - financing - trading costs
  financing_i = max(-w_i, 0) * borrow_bps_annual + |w_i| * funding_bps_annual   (per bar)
  trading cost_i = |target_i - w_i| * (fee_bps + slippage_bps) of the asset's class
Weights drift with prices between rebalances. A market that is closed (stale) or has no
price at execution time is not traded; its order stays pending until it can be filled.
A held asset with a missing return makes that bar's portfolio return NaN (never 0).
Weights on non-members (point-in-time universe) are forced to 0 at decision time.

Risk overlay at each decision (data up to the decision close only): per-asset cap
``max_weight``, optional volatility targeting (trailing covariance over ``vol_lookback``
session returns, scale capped by ``max_leverage``), then ``max_gross`` and ``max_net`` caps.

Optional execution model: a hypothesis with a top-level ``execution_model: {name: ...}`` section
is filled by the model registered under that name (registry "execution_model", e.g. the
``execution.lean`` plugin: maker/taker fees, volume-share slippage, limit/stop fills on bars,
perpetual funding). Without that section the engine behaves exactly as described above. A
configured model that is not mounted raises (the run is ERROR, never silently unmodelled).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def rebalance_mask(index: pd.DatetimeIndex, rule: str) -> np.ndarray:
    n = len(index)
    if rule == "daily":
        return np.ones(n, bool)
    if rule == "never" or n == 0:
        return np.zeros(n, bool)
    key = {"weekly": index.to_period("W"), "monthly": index.to_period("M"),
           "quarterly": index.to_period("Q")}[rule] if index.tz is None else \
        {"weekly": index.tz_localize(None).to_period("W"), "monthly": index.tz_localize(None).to_period("M"),
         "quarterly": index.tz_localize(None).to_period("Q")}[rule]
    k = np.asarray(key.astype(str))
    last = np.ones(n, bool)
    last[:-1] = k[:-1] != k[1:]          # last grid row of each period (known at that row: calendar)
    return last


class PortfolioEngine:
    name = "portfolio"

    def __init__(self, ctx=None):
        self.ctx = ctx

    def _execution_model(self, spec, bars, syms, classes, fee, slip, execution, capital):
        cfg = spec.get("execution_model")
        if not cfg:
            return None
        if not isinstance(cfg, dict) or not cfg.get("name"):
            raise ValueError("execution_model needs a name (e.g. {name: lean})")
        if self.ctx is None:
            raise RuntimeError("execution_model is configured but the engine has no plugin context")
        factory = self.ctx.lookup("execution_model", cfg["name"])
        return factory.build(cfg, bars, syms, classes, fee, slip, execution, capital)

    def run(self, bars, weights: pd.DataFrame, spec: dict) -> dict:
        p = dict(spec.get("portfolio") or {})
        idx, syms = bars.index, list(bars.symbols)
        T, N = len(idx), len(syms)
        ppy = float(bars.periods_per_year)
        assets = bars.assets
        classes = [assets[s].asset_class if s in assets else "equity" for s in syms]
        cm = spec.get("cost_models") or {}
        base_cost = spec.get("costs") or {}

        def model(ac, key, default=0.0):
            return float((cm.get(ac) or {}).get(key, base_cost.get(key, default)))

        fee = np.array([model(ac, "fee_bps") for ac in classes]) / 1e4
        slip = np.array([model(ac, "slippage_bps") for ac in classes]) / 1e4
        borrow = np.array([model(ac, "borrow_bps_annual") for ac in classes]) / 1e4 / ppy
        funding = np.array([model(ac, "funding_bps_annual") for ac in classes]) / 1e4 / ppy
        cash_rate = float(p.get("cash_rate_annual") or 0.0) / ppy
        execution = p.get("execution", "next_close")

        close = np.array(bars.close.reindex(columns=syms).to_numpy(float), copy=True)
        open_ = np.array(bars.open.reindex(columns=syms).to_numpy(float), copy=True)
        prev_close = np.vstack([np.full((1, N), np.nan), close[:-1]])
        r_cc = close / prev_close - 1.0
        r_on = open_ / prev_close - 1.0
        r_id = close / open_ - 1.0
        sess = bars.mask("session")
        tradable = (sess.reindex(index=idx, columns=syms).fillna(False).to_numpy(bool)
                    if sess is not None else np.isfinite(close))
        tradable = np.array(tradable, dtype=bool, copy=True)
        tradable &= np.isfinite(close) & (np.isfinite(open_) if execution == "next_open" else True)
        mem = bars.mask("member")
        member = (mem.reindex(index=idx, columns=syms).fillna(False).to_numpy(bool)
                  if mem is not None else np.ones((T, N), bool))
        stale = bars.mask("stale")
        stale_np = stale.reindex(index=idx, columns=syms).fillna(False).to_numpy(bool) if stale is not None \
            else np.zeros((T, N), bool)
        r_vol = np.where(stale_np, np.nan, r_cc)       # vol estimates use session returns only

        tgt = np.array(weights.reindex(index=idx, columns=syms).to_numpy(float), copy=True)
        sched = rebalance_mask(idx, p.get("rebalance", "monthly"))
        first = np.argmax(np.isfinite(tgt).any(axis=1)) if np.isfinite(tgt).any() else T
        if first < T:
            sched = sched.copy()
            sched[first] = True                          # initial allocation
        drift_thr = p.get("drift_threshold")

        w = np.zeros(N)
        pending = None                                   # target vector waiting to be filled
        last_target = np.zeros(N)
        out_ret = np.full(T, np.nan)
        held = np.zeros((T, N))
        contrib = np.zeros((T, N))
        tcost = np.zeros((T, N))
        fin = np.zeros((T, N))
        turn = np.zeros((T, N))
        cash_w = np.zeros(T)
        trades = []
        capital = float(p.get("capital") or 1_000_000)
        equity = 1.0
        xm = self._execution_model(spec, bars, syms, classes, fee, slip, execution, capital)

        def earn(w, r):
            legs = w * r
            missing = (w != 0) & ~np.isfinite(r)
            legs = np.where(np.isfinite(legs), legs, 0.0)
            c = 1.0 - w.sum()
            R = legs.sum() + c * cash_rate
            w_new = w * (1 + np.where(np.isfinite(r), r, 0.0)) / (1 + R) if (1 + R) > 0 else w
            return R, legs, missing.any(), w_new

        def execute(t, w, pending, px):
            if pending is None:
                return w, None, 0.0
            can = tradable[t]
            new = np.where(can, pending, w)
            d = new - w
            cost = np.abs(d) * (fee + slip)
            tcost[t] += cost
            turn[t] += np.abs(d)
            for i in np.nonzero(np.abs(d) > 1e-12)[0]:
                side = "buy" if d[i] > 0 else "sell"
                kind = "entry" if w[i] == 0 else ("exit" if abs(new[i]) < 1e-12 else "resize")
                fill = px[i] * (1 + slip[i]) if side == "buy" else px[i] * (1 - slip[i])
                mult = assets[syms[i]].multiplier if syms[i] in assets else 1.0
                qty = d[i] * equity * capital / (fill * mult) if fill and np.isfinite(fill) else float("nan")
                trades.append({"time": idx[t], "symbol": syms[i], "asset_class": classes[i], "kind": kind,
                               "side": side, "from_weight": float(w[i]), "to_weight": float(new[i]),
                               "price": float(fill), "contracts": float(qty), "cost": float(cost[i])})
            still = ~can & (np.abs(pending - w) > 1e-12)
            return new, (pending if still.any() else None), float(cost.sum())

        def execute_x(t, w, pending, px):
            # execution-model fills: cost = |d| * fee + d * (fill / mark - 1)
            if pending is None:
                return w, None, 0.0
            d_all = pending - w
            active = tradable[t] & (np.abs(d_all) > 1e-12)
            filled, fpx, frate = xm.fills(t, d_all, px, active, equity)
            new = np.where(filled, pending, w)
            d = new - w
            with np.errstate(invalid="ignore", divide="ignore"):
                cost = np.where(filled, np.abs(d) * frate + d * (fpx / px - 1.0), 0.0)
            tcost[t] += cost
            turn[t] += np.abs(d)
            for i in np.nonzero(np.abs(d) > 1e-12)[0]:
                side = "buy" if d[i] > 0 else "sell"
                kind = "entry" if w[i] == 0 else ("exit" if abs(new[i]) < 1e-12 else "resize")
                mult = assets[syms[i]].multiplier if syms[i] in assets else 1.0
                qty = d[i] * equity * capital / (fpx[i] * mult)
                trades.append({"time": idx[t], "symbol": syms[i], "asset_class": classes[i], "kind": kind,
                               "side": side, "from_weight": float(w[i]), "to_weight": float(new[i]),
                               "price": float(fpx[i]), "contracts": float(qty), "cost": float(cost[i])})
            xm.note_fills(w, new, fpx)
            still = (np.abs(pending - new) > 1e-12)
            return new, (pending if still.any() else None), float(cost.sum())

        def stops_x(t, w, pending, scale):
            # scale converts end-of-bar weight units into start-of-bar equity (price gaps are large)
            hits = xm.stops(t, w, tradable[t], equity)
            if not hits:
                return w, pending, 0.0
            w = w.copy()
            total = 0.0
            for i, fpx, frate in hits:
                d = -w[i]
                c = (abs(d) * frate + d * (fpx / close[t, i] - 1.0)) * scale   # marked at this close
                tcost[t, i] += c
                turn[t, i] += abs(d)
                total += c
                mult = assets[syms[i]].multiplier if syms[i] in assets else 1.0
                trades.append({"time": idx[t], "symbol": syms[i], "asset_class": classes[i], "kind": "stop",
                               "side": "sell" if d < 0 else "buy", "from_weight": float(w[i]), "to_weight": 0.0,
                               "price": float(fpx), "contracts": float(d * equity * capital / (fpx * mult)),
                               "cost": float(c)})
                w[i] = 0.0
                xm.entry[i] = np.nan
                if pending is not None:
                    pending = pending.copy()
                    pending[i] = 0.0                     # flat until the next decision
            if pending is not None and not (np.abs(pending - w) > 1e-12).any():
                pending = None
            return w, pending, total

        run_exec = execute if xm is None else execute_x

        for t in range(T):
            held[t] = w
            if execution == "next_open":
                R1, legs1, miss1, w = earn(w, r_on[t])
                w, pending, c = run_exec(t, w, pending, open_[t])
                R2, legs2, miss2, w = earn(w, r_id[t])
                R = (1 + R1) * (1 + R2) - 1 - c
                legs, miss = legs1 + legs2, miss1 or miss2
                if xm is not None:
                    w, pending, cs = stops_x(t, w, pending, (1 + R1) * (1 + R2))
                    R -= cs
            else:
                R1, legs, miss, w = earn(w, r_cc[t])
                if xm is not None:
                    w, pending, cs = stops_x(t, w, pending, 1 + R1)
                    R1 -= cs
                w, pending, c = run_exec(t, w, pending, close[t])
                R = R1 - c
            f = np.maximum(-held[t], 0) * borrow + np.abs(held[t]) * funding
            if xm is not None:
                fx_cost, fx_missing = xm.funding_cost(t, held[t])
                f = f + fx_cost
                miss = miss or fx_missing
            fin[t] = f
            R -= f.sum()
            contrib[t] = legs
            cash_w[t] = 1.0 - w.sum()
            out_ret[t] = np.nan if miss else R
            equity *= (1 + (R if np.isfinite(R) else 0.0))
            # decide at this close (uses data up to row t only)
            do = sched[t]
            if not do and drift_thr is not None and np.abs(w - last_target).max() > float(drift_thr):
                do = True
            if do and t >= first:
                tau = self._overlay(tgt[t], member[t], r_vol, t, p, ppy)
                last_target = tau
                pending = tau
                if xm is not None:
                    xm.on_decision(close[t])

        ret = pd.Series(out_ret, index=idx, name="return")
        frame = lambda a: pd.DataFrame(a, index=idx, columns=syms)
        trades_df = pd.DataFrame(trades, columns=["time", "symbol", "asset_class", "kind", "side",
                                                  "from_weight", "to_weight", "price", "contracts", "cost"])
        return {"returns": ret, "positions": frame(held), "turnover": frame(turn).sum(axis=1),
                "trades": trades_df, "contrib": frame(contrib), "costs": frame(tcost),
                "financing": frame(fin), "turnover_by_asset": frame(turn),
                "cash": pd.Series(cash_w, index=idx), "asset_returns": frame(r_cc)}

    @staticmethod
    def _overlay(target_row, member_row, r_vol, t, p, ppy):
        tau = np.where(np.isfinite(target_row), target_row, 0.0)
        tau = np.where(member_row, tau, 0.0)
        mw = float(p.get("max_weight") or 1.0)
        tau = np.clip(tau, -mw, mw)
        vt = p.get("vol_target")
        if vt:
            lb = int(p.get("vol_lookback") or 63)
            win = r_vol[max(0, t - lb + 1): t + 1]
            active = np.abs(tau) > 0
            if win.shape[0] >= max(10, lb // 2) and active.any():
                sub = pd.DataFrame(win[:, active])
                cov = sub.cov(min_periods=max(10, lb // 2)).to_numpy()
                if np.isfinite(cov).all():
                    var = float(tau[active] @ cov @ tau[active]) * ppy
                    if var > 0:
                        scale = float(vt) / math.sqrt(var)
                        gross = np.abs(tau).sum()
                        cap = float(p.get("max_leverage") or 1.0) / gross if gross > 0 else 1.0
                        tau = tau * min(scale, cap)
        g = np.abs(tau).sum()
        mg = float(p.get("max_gross") or 1.0)
        if g > mg:
            tau = tau * (mg / g)
        net = tau.sum()
        mn = float(p.get("max_net") or 1.0)
        if abs(net) > mn:
            tau = tau * (mn / abs(net))
        return tau


def apply(ctx, config):
    ctx.provide("portfolio_engine", PortfolioEngine(ctx))
