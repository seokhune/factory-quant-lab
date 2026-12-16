"""paper.engine - simulated fills, positions, cash and PnL in the paper ledger (service ``paper_engine``).

Nothing here talks to a broker. A step processes each new complete bar once:

1. earn the bar with the weights held since the previous bar (prices recorded at that step),
2. fill pending orders at this bar's public price (close for ``next_close``, open for
   ``next_open``) with the sealed per-asset-class fee + slippage, unless the market is closed,
3. decide new targets from data up to this bar's close only (sealed strategy + risk overlay)
   on the sealed rebalance schedule; they are filled at the next bar.

This mirrors ``engine.portfolio`` bar for bar, so a shadow backtest over the same bars gives
the live-vs-backtest drift (tracking error, Sharpe so far, drawdown). A v1 single-source
hypothesis is paper traded as a daily-rebalanced portfolio with next-open fills and its sealed
fee + slippage.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from qlab.core import integrity
from qlab.core import paper as pcore
from qlab.core import universe as uni
from qlab.plugins.engine_portfolio import PortfolioEngine, rebalance_mask


def paper_spec(spec: dict) -> dict:
    """Spec the paper engine and the shadow backtest both run (identical by construction)."""
    s = dict(spec)
    if spec.get("portfolio") is None:
        mg = float((spec.get("risk") or {}).get("max_gross", 1.0))
        s["portfolio"] = dict(integrity.PORTFOLIO_DEFAULTS, rebalance="daily", execution="next_open",
                              max_gross=mg, max_net=mg, max_weight=mg)
        c = spec.get("costs") or {}
        s["cost_models"] = {"equity": {"fee_bps": c.get("fee_bps", 0), "slippage_bps": c.get("slippage_bps", 0),
                                       "borrow_bps_annual": 0.0, "funding_bps_annual": 0.0}}
    return s


def _next_grid_date(bars, t: pd.Timestamp, policy: dict, ctx) -> pd.Timestamp:
    g = (policy or {}).get("grid", "business_days")
    if g == "all_days":
        return t + pd.Timedelta(days=1)
    if isinstance(g, str) and g.startswith("calendar:"):
        cal = ctx.registry("calendar").get(g.split(":", 1)[1])
        if cal is not None:
            s = cal.sessions(t + pd.Timedelta(days=1), t + pd.Timedelta(days=14))
            if len(s):
                return pd.Timestamp(s[0]).tz_localize("UTC")
    if bars.timeframe == "1d" and bars.periods_per_year >= 360 and not bars.is_multi:
        return t + pd.Timedelta(days=1)
    return t + pd.offsets.BDay(1)


def _is_rebalance_day(rule, t, nxt):
    if rule == "daily":
        return True
    if rule == "never":
        return False
    per = {"weekly": "W", "monthly": "M", "quarterly": "Q"}[rule]
    a, b = t.tz_localize(None).to_period(per), nxt.tz_localize(None).to_period(per)
    return a != b


def _f(x):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else float(x)


class PaperEngine:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lab = ctx.lab

    # -- start --------------------------------------------------------------
    def start(self, hid: str, exploratory: bool = False, replay_from: str = None, capital: float = 1_000_000):
        lab = self.lab
        if pcore.active_session(lab, hid):
            raise pcore.PaperError(f"'{hid}' already has an active paper session (stop it first)")
        elig = pcore.eligibility(lab, hid, exploratory)
        spec = elig["spec"]
        feed = self.ctx.get("paper_feed")
        if replay_from:
            start_bar = pd.Timestamp(replay_from, tz="UTC")
            pcore.replay_allowed(lab, hid, start_bar)
            bars = feed.bars(spec, asof=None)
            later = bars.index[bars.index >= start_bar]
            if not len(later):
                raise pcore.PaperError("no stored bar on/after the replay start")
            start_bar, mode = later[0], "replay"
        else:
            bars = feed.bars(spec)
            if not len(bars.index):
                raise pcore.PaperError("the feed returned no bars")
            start_bar, mode = None, "live"          # first bar strictly after the latest one now
        n = sum(1 for s in pcore.sessions(lab).values() if s["hypothesis_id"] == hid) + 1
        sid = f"{hid}#{n}"
        payload = {"session": sid, "seal_hash": elig["seal_hash"], "label": elig["label"], "mode": mode,
                   "corrected_at_start": elig["corrected"], "capital": float(capital),
                   "start_bar": str(start_bar) if start_bar is not None else None,
                   "after_bar": str(bars.index[-1]) if mode == "live" else None,
                   "spec_sha256": integrity.sha256_hex(integrity.canonical_json(paper_spec(spec))),
                   "insample": {k: elig["insample_metrics"].get(k) for k in ("sharpe", "max_drawdown", "volatility", "cagr")},
                   "simulation_only": True}
        e = pcore.paper_ledger(lab).append("paper_start", hid, None, payload)
        return {"session": sid, "label": elig["label"], "mode": mode, "ledger_hash": e["hash"],
                "start_bar": payload["start_bar"], "after_bar": payload["after_bar"]}

    # -- step ---------------------------------------------------------------
    def step(self, hid: str, max_bars: int = None, until: str = None) -> dict:
        lab, ctx = self.lab, self.ctx
        sess = pcore.active_session(lab, hid)
        if sess is None:
            raise pcore.PaperError(f"no active paper session for '{hid}' (python -m qlab paper start {hid})")
        spec = paper_spec(pcore.check_seal_lock(lab, sess))
        sp = sess["start"]["payload"]
        mode = sp["mode"]
        bars = ctx.get("paper_feed").bars(spec, asof=None)
        done = {pd.Timestamp(e["payload"]["bar"]) for e in sess["steps"]}
        last = max(done) if done else None
        if mode == "live":
            floor = pd.Timestamp(sp["after_bar"])
            todo = bars.index[(bars.index > floor) & ((bars.index > last) if last is not None else True)]
        else:
            floor = pd.Timestamp(sp["start_bar"])
            todo = bars.index[(bars.index >= floor) & ((bars.index > last) if last is not None else True)]
            if max_bars is None and until is None:
                max_bars = 1                       # replay advances one bar per step by default
        if until is not None:
            todo = todo[todo <= pd.Timestamp(until, tz="UTC")]
        if max_bars is not None:
            todo = todo[:max_bars]
        written = []
        for t in todo:
            if t in done:                          # idempotent per bar
                continue
            sess = pcore.active_session(lab, hid)
            entry = self._step_bar(sess, spec, bars, t)
            written.append(entry["payload"]["bar"])
        return {"session": sess["id"], "new_bars": written, "skipped": len(written) == 0}

    def _state(self, sess):
        if not sess["steps"]:
            return {"w": {}, "pending": None, "nav": 1.0, "last_target": {}, "close": {}, "open": {}}
        p = sess["steps"][-1]["payload"]
        return {"w": p["weights"], "pending": p["pending"], "nav": p["nav"], "last_target": p["last_target"],
                "close": p["prices"]["close"], "open": p["prices"]["open"]}

    def _step_bar(self, sess, spec, bars, t):
        lab = self.lab
        p = spec["portfolio"]
        syms = list(bars.symbols)
        upto = bars.take(np.asarray(bars.index <= t))
        st = self._state(sess)
        assets = bars.assets
        classes = [assets[s].asset_class if s in assets else "equity" for s in syms]
        cm = spec.get("cost_models") or {}
        fee = np.array([float((cm.get(c) or {}).get("fee_bps", 0)) for c in classes]) / 1e4
        slip = np.array([float((cm.get(c) or {}).get("slippage_bps", 0)) for c in classes]) / 1e4
        ppy = float(bars.periods_per_year)
        borrow = np.array([float((cm.get(c) or {}).get("borrow_bps_annual", 0)) for c in classes]) / 1e4 / ppy
        funding = np.array([float((cm.get(c) or {}).get("funding_bps_annual", 0)) for c in classes]) / 1e4 / ppy
        cash_rate = float(p.get("cash_rate_annual") or 0.0) / ppy
        close = upto.close.iloc[-1].reindex(syms).to_numpy(float)
        open_ = upto.open.iloc[-1].reindex(syms).to_numpy(float)
        prev_close = np.array([np.nan if st["close"].get(s) is None else st["close"][s] for s in syms], float)
        w = np.array([float(st["w"].get(s, 0.0)) for s in syms])
        pend = None if st["pending"] is None else np.array([float(st["pending"].get(s, 0.0)) for s in syms])
        sess_mask = upto.mask("session")
        tradable = (sess_mask.iloc[-1].reindex(syms).fillna(False).to_numpy(bool) if sess_mask is not None
                    else np.ones(len(syms), bool)) & np.isfinite(close)
        execution = p.get("execution", "next_close")
        if execution == "next_open":
            tradable &= np.isfinite(open_)
        held = w.copy()
        fills = []

        def earn(w, r):
            missing = (w != 0) & ~np.isfinite(r)
            legs = np.where(np.isfinite(w * r), w * r, 0.0)
            R = legs.sum() + (1 - w.sum()) * cash_rate
            w2 = w * (1 + np.where(np.isfinite(r), r, 0.0)) / (1 + R) if 1 + R > 0 else w
            return R, missing.any(), w2

        def execute(w, pend, px):
            if pend is None:
                return w, None, 0.0
            new = np.where(tradable, pend, w)
            d = new - w
            cost = np.abs(d) * (fee + slip)
            for i in np.nonzero(np.abs(d) > 1e-12)[0]:
                side = "buy" if d[i] > 0 else "sell"
                fill = px[i] * (1 + slip[i]) if side == "buy" else px[i] * (1 - slip[i])
                fills.append({"symbol": syms[i], "side": side, "from_weight": _f(w[i]), "to_weight": _f(new[i]),
                              "price": _f(fill), "cost": _f(cost[i]), "simulated": True})
            still = ~tradable & (np.abs(pend - w) > 1e-12)
            return new, (pend if still.any() else None), float(cost.sum())

        if execution == "next_open":
            prev_open_close = prev_close
            R1, m1, w = earn(w, open_ / prev_open_close - 1.0)
            w, pend, c = execute(w, pend, open_)
            R2, m2, w = earn(w, close / open_ - 1.0)
            R, miss = (1 + R1) * (1 + R2) - 1 - c, m1 or m2
        else:
            R1, miss, w = earn(w, close / prev_close - 1.0)
            w, pend, c = execute(w, pend, close)
            R = R1 - c
        fin = np.maximum(-held, 0) * borrow + np.abs(held) * funding
        R -= fin.sum()
        nav = st["nav"] * (1 + (R if np.isfinite(R) else 0.0))
        # decide at this close
        first = not any(e["payload"].get("decided") for e in sess["steps"])
        nxt = _next_grid_date(upto, t, (bars.meta or {}).get("policy"), self.ctx)
        do = first or _is_rebalance_day(p.get("rebalance", "monthly"), t, nxt)
        last_target = np.array([float(st["last_target"].get(s, 0.0)) for s in syms])
        if not do and p.get("drift_threshold") is not None and np.abs(w - last_target).max() > float(p["drift_threshold"]):
            do = True
        target_row = None
        if do:
            strat = self.ctx.lookup("strategy", spec["strategy"]["name"])(**(spec["strategy"].get("params") or {}))
            tw = strat.target_weights(upto)
            row = tw.reindex(columns=syms).iloc[-1].to_numpy(float)
            if np.isfinite(row).any() or not first:
                mem = upto.mask("member")
                member = mem.iloc[-1].reindex(syms).fillna(False).to_numpy(bool) if mem is not None else np.ones(len(syms), bool)
                r_vol = (upto.close / upto.close.shift(1) - 1.0)
                stale = upto.mask("stale")
                if stale is not None:
                    r_vol = r_vol.mask(stale.reindex_like(r_vol).fillna(False).astype(bool))
                tau = PortfolioEngine._overlay(row, member, r_vol.reindex(columns=syms).to_numpy(float),
                                               len(upto.index) - 1, p, ppy)
                pend, last_target, target_row = tau, tau, tau
        payload = {
            "session": sess["id"], "bar": str(t), "seal_hash": sess["start"]["payload"]["seal_hash"],
            "return": _f(R) if not miss else None, "nav": _f(nav), "cost": _f(c), "financing": _f(fin.sum()),
            "weights": {s: _f(x) for s, x in zip(syms, w)},
            "pending": None if pend is None else {s: _f(x) for s, x in zip(syms, pend)},
            "last_target": {s: _f(x) for s, x in zip(syms, last_target)},
            "decided": bool(target_row is not None), "fills": fills,
            "prices": {"close": {s: _f(x) for s, x in zip(syms, close)},
                       "open": {s: _f(x) for s, x in zip(syms, open_)}},
            "cash": _f(1 - w.sum()), "simulation_only": True,
            "stepped_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        payload["bar_sha256"] = integrity.sha256_hex(integrity.canonical_json(payload["prices"]))
        return pcore.paper_ledger(lab).append("paper_step", sess["hypothesis_id"], None, payload)

    # -- stop ---------------------------------------------------------------
    def stop(self, hid: str, reason: str = "") -> dict:
        sess = pcore.active_session(self.lab, hid)
        if sess is None:
            raise pcore.PaperError(f"no active paper session for '{hid}'")
        e = pcore.paper_ledger(self.lab).append("paper_stop", hid, None, {"session": sess["id"], "reason": reason})
        return {"session": sess["id"], "ledger_hash": e["hash"]}

    # -- drift --------------------------------------------------------------
    def drift(self, sess) -> dict:
        """Paper vs shadow backtest (engine.portfolio over the same bars, same sealed spec)."""
        spec = paper_spec(integrity.load_sealed(self.lab, sess["hypothesis_id"], "insample")[0])
        steps = sess["steps"]
        paper = pd.Series({pd.Timestamp(e["payload"]["bar"]): e["payload"]["return"] for e in steps}, dtype=float)
        nav = pd.Series({pd.Timestamp(e["payload"]["bar"]): e["payload"]["nav"] for e in steps}, dtype=float)
        out = {"paper_returns": paper, "paper_nav": nav, "shadow_returns": None}
        if len(paper):
            bars = self.ctx.get("paper_feed").bars(spec, asof=paper.index[-1])
            strat = self.ctx.lookup("strategy", spec["strategy"]["name"])(**(spec["strategy"].get("params") or {}))
            tw = strat.target_weights(bars)
            tw = tw.where(pd.Series(tw.index >= paper.index[0], index=tw.index), other=np.nan)
            sh = PortfolioEngine().run(bars, tw, spec)["returns"].reindex(paper.index)
            out["shadow_returns"] = sh
        ins = sess["start"]["payload"].get("insample") or {}
        out["stats"] = drift_stats(paper, out["shadow_returns"], float(self._ppy(spec)), ins)
        return out

    def _ppy(self, spec):
        from qlab.core import align
        u = spec["universe"]
        if uni.is_multi(u):
            return align.grid_periods_per_year(u.get("calendar_policy") or {})
        return self.ctx.lookup("data", u["source"]).periods_per_year(u["timeframe"])


def drift_stats(paper: pd.Series, shadow, ppy: float, insample: dict) -> dict:
    """Tracking error (annualised std of paper - shadow), Sharpe so far, drawdown, vs in-sample."""
    r = paper.dropna()
    n = len(r)
    sharpe = None
    if n >= 3 and float(r.std(ddof=1)) > 0:
        sharpe = float(r.mean() / r.std(ddof=1) * math.sqrt(ppy))
    eq = (1 + r).cumprod()
    mdd = float((eq / eq.cummax() - 1).min()) if n else None
    total = float(eq.iloc[-1] - 1) if n else None
    te = None
    shadow_total = None
    if shadow is not None:
        d = (paper - shadow).dropna()
        if len(d) >= 2:
            te = float(d.std(ddof=1) * math.sqrt(ppy))
        elif len(d) == 1:
            te = float(abs(d.iloc[0]) * math.sqrt(ppy))
        s = shadow.dropna()
        shadow_total = float((1 + s).prod() - 1) if len(s) else None
    return {"n_bars": int(len(paper)), "n_valid": n, "total_return": total, "sharpe_so_far": sharpe,
            "max_drawdown": mdd, "tracking_error": te, "shadow_total_return": shadow_total,
            "insample_sharpe": insample.get("sharpe"), "insample_max_drawdown": insample.get("max_drawdown"),
            "sharpe_gap": (sharpe - insample["sharpe"]) if sharpe is not None and insample.get("sharpe") is not None else None}


def apply(ctx, config):
    ctx.provide("paper_engine", PaperEngine(ctx))
