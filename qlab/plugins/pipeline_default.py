"""pipeline.default - draft -> seal -> run -> verify -> report.

Replaceable: any plugin may provide the "pipeline" service instead. Whatever
pipeline is used, the CLI re-runs the core integrity checks afterwards, and a
run whose record lacks any required gate can never count as PASS.
"""
from __future__ import annotations

import traceback
from datetime import datetime, timezone

import pandas as pd
import yaml

from qlab import __version__
from qlab.core import integrity
from qlab.core.types import ERROR, PASS, GateResult, Run

DISCLAIMER = ("Backtest results are hypothetical, are not proof of future performance, "
              "and are not investment advice.")

TEMPLATE = {
    "id": None,
    "title": None,
    "statement": None,
    "universe": {"source": "csv", "symbols": ["BTCUSDT"], "timeframe": "1d",
                 "options": {"path": "data/sample/{symbol}_{timeframe}.csv"}},
    "strategy": {"name": "sma_cross", "params": {"fast": 50, "slow": 200}},
    "period": {"start": "2018-01-01", "end": "2023-12-31"},
    "costs": {"fee_bps": 10, "slippage_bps": 5},
    "metrics": ["total_return", "cagr", "sharpe", "sortino", "max_drawdown", "volatility",
                "n_trades", "exposure"],
    "pass_criteria": [
        {"metric": "sharpe", "op": ">=", "value": 0.5},
        {"metric": "max_drawdown", "op": ">=", "value": -0.6},
        {"metric": "n_trades", "op": ">=", "value": 3},
    ],
}


class DefaultPipeline:
    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.lab = ctx.lab

    # -- draft -------------------------------------------------------------
    def draft(self, hid: str, title: str = "", statement: str = "", overrides: dict | None = None,
              force: bool = False) -> str:
        path = self.lab.draft_path(hid)
        if path.exists() and not force:
            raise FileExistsError(f"hypotheses/{hid}.yaml already exists (edit it, or choose a new id)")
        if integrity.Ledger(self.lab.ledger_path).find("seal", hid):
            raise integrity.SealError(f"'{hid}' is already sealed; choose a new id")
        spec = yaml.safe_load(yaml.safe_dump(TEMPLATE))
        spec.update({"id": hid, "title": title or hid, "statement": statement or "TODO: one falsifiable sentence"})
        for k, v in (overrides or {}).items():
            spec[k] = v
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True), encoding="utf-8")
        self.ctx.emit("hypothesis.drafted", hypothesis_id=hid, path=str(path))
        return str(path)

    # -- seal --------------------------------------------------------------
    def seal(self, hid: str, phase: str = "insample") -> dict:
        out = integrity.seal(self.lab, self.ctx, hid, phase)
        self.ctx.emit("hypothesis.sealed", hypothesis_id=hid, phase=phase, seal_hash=out["seal_hash"])
        out.pop("run_token", None)  # the token stays in the ledger; nobody needs to handle it
        return out

    # -- run ---------------------------------------------------------------
    def run(self, hid: str, phase: str = "insample") -> dict:
        lab, ctx = self.lab, self.ctx
        seal_ev = integrity.check_run_allowed(lab, hid, phase)  # one run per seal
        spec, seal_hash, _ = integrity.load_sealed(lab, hid, phase)
        run = Run(lab=lab, hypothesis_id=hid, phase=phase, spec=spec, seal_hash=seal_hash, seal_event=seal_ev)
        gates: list = []
        seen: list = []

        def note(res, gname):
            if res is None:
                return
            gates.append(res)
            if gname not in seen:
                seen.append(gname)
            ctx.emit("gate.checked", hypothesis_id=hid, phase=phase, gate=res.gate, status=res.status)

        registered = ctx.registry("gate")
        for gname, gate in registered.items():
            note(gate.before_run(ctx, run), gname)
        ctx.emit("run.started", hypothesis_id=hid, phase=phase)

        series = pd.DataFrame()
        trades = pd.DataFrame()
        blocked = any(g.status != PASS for g in gates)
        if not blocked:
            try:
                series, trades = self._compute(run)
            except Exception as exc:  # lookahead, holdout, data errors... -> ERROR, never silent
                kind = type(exc).__name__
                gates.append(GateResult("core.compute", ERROR, f"{kind}: {exc}",
                                        {"trace": traceback.format_exc(limit=3)}))
        result = {"metrics": run.metrics}
        for gname, gate in registered.items():
            note(gate.after_run(ctx, run, result), gname)
        gates.extend(integrity.post_run_verify(lab, ctx, hid, phase, seen))
        criteria = integrity.evaluate_criteria(spec["pass_criteria"], run.metrics) if run.metrics else []
        verdict = integrity.decide_verdict(gates, criteria)
        if not run.metrics:
            verdict = ERROR
        result = {
            "hypothesis_id": hid, "phase": phase, "title": spec.get("title"),
            "statement": spec.get("statement"), "seal_hash": seal_hash,
            "attempt_no": seal_ev["payload"].get("attempt_no"),
            "verdict": verdict, "gates": [g.to_dict() for g in gates], "criteria": criteria,
            "metrics": run.metrics, "data_range": run.data_range, "spec": spec,
            "trades": trades.assign(time=trades["time"].astype(str)).to_dict("records") if len(trades) else [],
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "qlab_version": __version__, "gates_seen": seen, "disclaimer": DISCLAIMER,
        }
        path, sha = integrity.write_result(lab, hid, phase, result, series)
        integrity.record_run(lab, hid, phase, seal_ev["payload"]["run_token"], sha, result, seen)
        ctx.emit("run.finished", hypothesis_id=hid, phase=phase, result_path=str(path))
        ctx.emit("verdict.decided", hypothesis_id=hid, phase=phase, verdict=verdict)
        return {"result_path": str(path), "verdict": verdict, "metrics": run.metrics,
                "gates": [g.to_dict() for g in gates], "criteria": criteria}

    def _compute(self, run: Run):
        lab, ctx, spec = self.lab, self.ctx, run.spec
        bars = integrity.load_bars_guarded(lab, ctx, spec, run.phase)
        if not len(bars.index):
            raise ValueError("no data in the requested period")
        strat = ctx.lookup("strategy", spec["strategy"]["name"])(**(spec["strategy"].get("params") or {}))
        weights = integrity.causality_probe(strat, bars, max_gross=float(spec["risk"].get("max_gross", 1.0)))
        out = ctx.get("engine").run(bars, weights, spec["costs"])
        start = pd.Timestamp(spec["period"]["start"], tz="UTC")
        end = pd.Timestamp(spec["period"]["end"], tz="UTC") if spec["period"].get("end") else None
        r = out["returns"].loc[start:end]
        pos = out["positions"].loc[start:end]
        tr = out["trades"]
        if len(tr):
            tr = tr[(tr["time"] >= start) & ((tr["time"] <= end) if end is not None else True)]
        if not len(r):
            raise ValueError("evaluation window is empty")
        mctx = {"periods_per_year": bars.periods_per_year, "positions": pos, "trades": tr,
                "turnover": out["turnover"].loc[start:end]}
        from qlab.plugins.metrics_core import ALWAYS
        names = list(dict.fromkeys(list(spec["metrics"]) + list(ALWAYS)))
        for name in names:
            run.metrics[name] = ctx.lookup("metric", name)(r, mctx)
        n_missing = int(r.isna().sum())
        run.data_range = {"first_bar": str(bars.index[0]), "last_bar": str(bars.index[-1]),
                          "eval_start": str(r.index[0]), "eval_end": str(r.index[-1]),
                          "n_eval_bars": int(len(r)), "n_missing_returns": n_missing,
                          "periods_per_year": bars.periods_per_year}
        if n_missing / len(r) > float(lab.settings.get("max_missing_fraction", 0.01)):
            raise ValueError(f"{n_missing} of {len(r)} returns are missing - data quality too low to judge")
        sym = bars.symbols[0]
        valid = r.dropna()
        equity = (1 + valid).cumprod().reindex(r.index).ffill()  # display only; missing returns stay NaN below
        bench_ret = (bars.open[sym].shift(-1) / bars.open[sym] - 1).loc[r.index]
        bench = (1 + bench_ret.dropna()).cumprod().reindex(r.index).ffill()
        win = bars.slice(r.index[0], r.index[-1])
        series = pd.DataFrame({
            "open": win.open[sym], "high": win.field("high")[sym], "low": win.field("low")[sym],
            "close": win.close[sym], "return": r, "equity": equity,
            "drawdown": equity / equity.cummax() - 1, "position": pos.abs().sum(axis=1),
            "benchmark_equity": bench,
        })
        series.index.name = "time"
        return series, tr

    # -- report ------------------------------------------------------------
    def report(self, hid: str) -> dict:
        path = self.ctx.get("reporter").write(hid)
        self.ctx.emit("report.written", hypothesis_id=hid, path=str(path))
        dash = self.ctx.get("dashboard").write()
        self.ctx.emit("dashboard.written", path=str(dash))
        return {"report": str(path), "dashboard": str(dash)}


def apply(ctx, config):
    ctx.provide("pipeline", DefaultPipeline(ctx))
