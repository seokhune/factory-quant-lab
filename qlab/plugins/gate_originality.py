"""gate.originality - duplicate and complexity check (``validation.originality``).

Sealed config keys: ``max_params`` (required), ``max_corr`` (0.9), ``min_overlap`` (60).

Complexity cap - checked when the hypothesis is sealed (the seal is refused) and again before the
run (ERROR, so a bypassed seal check cannot slip through):
    the strategy's free parameter count = every parameter it takes (``defaults``) plus its
    declared extra rules (optional class attribute ``n_rules``). It must not exceed the sealed
    ``max_params``; leaving ``max_params`` out while configuring the gate is an error.

Duplicate check - after the in-sample run, the hypothesis' eval-window net returns are correlated
with the stored in-sample results (``series.csv`` return and every ``trials.csv`` column) of every
OTHER hypothesis sealed earlier in the ledger. max |corr| >= ``max_corr`` is FAIL (a re-labelled
copy of an earlier attempt). Only in-sample results are read, never a holdout result, and the
current returns are in-sample too, so nothing past ``lab.holdout_start`` is touched. Pairs with
fewer than ``min_overlap`` common bars cannot be compared and are listed as such. The holdout
phase of a hypothesis passes this check by reference to its in-sample run.
"""
from __future__ import annotations

import math

import pandas as pd

from qlab.core import integrity
from qlab.core.types import ERROR, FAIL, PASS, Gate, GateResult


def param_count(cls) -> int:
    return len(getattr(cls, "defaults", {}) or {}) + int(getattr(cls, "n_rules", 0) or 0)


def complexity_errors(spec, ctx):
    cfg = (spec.get("validation") or {}).get("originality")
    if cfg is None:
        return []
    if not isinstance(cfg, dict):
        return ["validation.originality must be a mapping with max_params"]
    errs = []
    mp = cfg.get("max_params")
    if mp is None or isinstance(mp, bool) or not isinstance(mp, int) or mp < 0:
        errs.append("validation.originality.max_params must be declared as an integer >= 0 "
                    "(the number of free parameters/rules the strategy may use)")
    mc = cfg.get("max_corr", 0.9)
    if isinstance(mc, bool) or not isinstance(mc, (int, float)) or not 0 < mc <= 1:
        errs.append("validation.originality.max_corr must be in (0, 1]")
    name = (spec.get("strategy") or {}).get("name")
    if errs or ctx is None or name not in ctx.registry("strategy"):
        return errs
    n = param_count(ctx.lookup("strategy", name))
    if n > mp:
        errs.append(f"strategy '{name}' has {n} free parameters/rules, more than "
                    f"validation.originality.max_params={mp}")
    return errs


def prior_return_streams(lab, exclude):
    """{label: Series} of stored in-sample returns of every other sealed hypothesis."""
    out = {}
    for e in integrity.Ledger(lab.ledger_path).find("seal", phase="insample"):
        hid = e["hypothesis_id"]
        if hid == exclude:
            continue
        d = lab.result_dir(hid, "insample")
        try:
            if (d / "series.csv").exists():
                f = pd.read_csv(d / "series.csv", index_col=0, parse_dates=True)
                if "return" in f:
                    out[hid] = f["return"]
            if (d / "trials.csv").exists():
                t = pd.read_csv(d / "trials.csv", index_col=0, parse_dates=True)
                for c in t.columns:
                    out[f"{hid}:{c}"] = t[c]
        except Exception:
            continue
    return out


def _utc(s):
    s = pd.Series(s, dtype=float)
    s.index = pd.to_datetime(s.index, utc=True)
    return s


class OriginalityGate(Gate):
    name = "originality"

    def validate_spec(self, spec, ctx):
        return complexity_errors(spec, ctx)

    def before_run(self, ctx, run):
        if (run.spec.get("validation") or {}).get("originality") is None:
            return None
        errs = complexity_errors(run.spec, ctx)
        if errs:
            return GateResult(self.name, ERROR, "; ".join(errs))
        return None   # the PASS/FAIL comes after the run

    def after_run(self, ctx, run, result):
        cfg = (run.spec.get("validation") or {}).get("originality")
        if cfg is None:
            return None
        errs = complexity_errors(run.spec, ctx)
        if errs:
            return GateResult(self.name, ERROR, "; ".join(errs))
        n_par = param_count(ctx.lookup("strategy", run.spec["strategy"]["name"]))
        if run.phase != "insample":
            return GateResult(self.name, PASS, f"{n_par} params <= {cfg['max_params']}; duplicate check "
                                               f"was done on the in-sample run", {"n_params": n_par})
        rf = run.artifacts.get("returns_frame")
        if rf is None:
            return GateResult(self.name, ERROR, "no in-sample returns to compare")
        mine = _utc(rf["return"])
        hs = run.lab.settings.get("holdout_start")
        if hs is not None and len(mine) and mine.index.max() >= pd.Timestamp(hs, tz="UTC"):
            return GateResult(self.name, ERROR, "current returns reach into the holdout window")
        thr = float(cfg.get("max_corr", 0.9))
        min_ov = int(cfg.get("min_overlap", 60))
        corrs, too_short = {}, []
        for label, s in prior_return_streams(run.lab, run.hypothesis_id).items():
            s = _utc(s)
            if hs is not None:
                s = s[s.index < pd.Timestamp(hs, tz="UTC")]
            both = pd.concat([mine, s], axis=1, join="inner").dropna()
            if len(both) < min_ov or both.iloc[:, 0].std() == 0 or both.iloc[:, 1].std() == 0:
                too_short.append(label)
                continue
            c = float(both.iloc[:, 0].corr(both.iloc[:, 1]))
            if math.isnan(c):
                too_short.append(label)
            else:
                corrs[label] = c
        data = {"n_params": n_par, "max_params": cfg["max_params"], "max_corr": thr,
                "correlations": dict(sorted(corrs.items(), key=lambda kv: -abs(kv[1]))[:20]),
                "not_comparable": too_short[:50]}
        if not corrs:
            return GateResult(self.name, PASS, f"{n_par} params <= {cfg['max_params']}; no earlier in-sample "
                                               f"result to compare ({len(too_short)} not comparable)", data)
        top, c = max(corrs.items(), key=lambda kv: abs(kv[1]))
        run.metrics["max_abs_corr_prior"] = abs(c)
        data["most_similar"] = top
        status = FAIL if abs(c) >= thr else PASS
        word = "duplicate of" if status == FAIL else "most similar to"
        return GateResult(self.name, status, f"{word} {top}: |corr| {abs(c):.3f} (fail at >= {thr}); "
                                             f"{n_par} params <= {cfg['max_params']}", data)


def apply(ctx, config):
    ctx.register("gate", "originality", OriginalityGate())
