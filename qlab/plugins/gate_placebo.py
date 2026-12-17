"""gate.placebo - placebo and multiple-comparison tests against luck.

Registers two validation gates. Each is configured (and thereby sealed and required) under the
hypothesis' ``validation`` block; an unconfigured gate does nothing.

``validation.placebo`` - circular-shift placebo (timing test)
    The eval-window rows of the strategy's sealed target weights are rotated by a random offset
    (``np.roll`` along time, all assets together), so the weights keep their exact distribution,
    turnover and cross-section but lose their alignment with the returns. The engine re-runs each
    placebo with the sealed costs and the metric is recomputed. Offsets closer than
    ``max(min_block, min_shift * T)`` bars to 0 (or T) are excluded so a placebo is never a
    near-copy of the real alignment.
    p = (1 + #{placebo metric >= observed}) / (1 + n). An undefined placebo metric counts as
    ">= observed" (conservative). Constant weights cannot beat their own rotations, so a pure
    buy-and-hold gets p = 1: this gate tests timing skill only.
    Sealed keys: n (1000), seed (0), metric sharpe|mean (sharpe), min_shift (0.1),
    min_block (20), max_p (0.05). PASS needs p <= max_p.

``validation.reality_check`` - Hansen SPA, White Reality Check, Romano-Wolf StepM
    Needs the optional ``arch`` package (NCSA licence): ``pip install -e .[stats]``. Without it the
    gate is ERROR. Models = every configuration of the sealed ``validation.param_grid`` plus the
    sealed parameters (or the sealed strategy alone). Losses are negative net returns; the
    benchmark is ``zero`` (cash, default) or ``asset`` (the run's buy-and-hold / equal-weight
    benchmark). Stationary block bootstrap; the mean block length is
    ``arch.bootstrap.optimal_block_length`` of the loss differentials unless ``block_size`` is
    sealed.
    * ``spa``   Hansen (2005) SPA, studentized, consistent p-value <= max_p.
    * ``rc``    White (2000) Reality Check (not studentized, upper p-value) <= max_p.
    * ``stepm`` Romano & Wolf (2005) StepM at size max_p: the sealed configuration must be among
                the models found superior to the benchmark.
    Sealed keys: tests ([spa, rc, stepm]), benchmark (zero), max_p (0.05), reps (1000), seed (0),
    block_size (null = automatic). PASS needs every listed test to pass.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from qlab.core.types import ERROR, FAIL, PASS, Gate, GateResult
from qlab.plugins._validation_common import cfg_name, sharpe, trial_matrix

ARCH_MISSING = ("the optional 'arch' package is not installed (needed for SPA / Reality Check / StepM): "
                "pip install -e .[stats]")


def _metric(r, name, ppy):
    r = pd.Series(r).dropna()
    if name == "mean":
        return float(r.mean()) if len(r) >= 3 else None
    return sharpe(r, ppy)


def circular_shift_placebo(weights, evaluate_weights, eval_mask, observed, *, n=1000, seed=0,
                           metric="sharpe", ppy=252, min_shift=0.1, min_block=20):
    """Placebo distribution of ``metric`` under circular shifts of the eval-window weight rows.

    ``evaluate_weights(w) -> returns``; ``eval_mask``: boolean array over ``weights`` rows.
    Returns dict with p, n, n_undefined, offsets range and a few quantiles of the placebo metric."""
    w = weights.copy()
    rows = np.nonzero(np.asarray(eval_mask, dtype=bool))[0]
    T = len(rows)
    lo = max(int(min_block), int(math.ceil(float(min_shift) * T)), 1)
    hi = T - lo
    if hi < lo:
        return {"p": None, "reason": f"eval window of {T} bars is too short for a minimum shift of {lo}"}
    rng = np.random.default_rng(int(seed))
    offsets = rng.integers(lo, hi + 1, size=int(n))
    block = w.iloc[rows].to_numpy(dtype=float)
    vals, exceed, undefined = [], 0, 0
    for k in offsets:
        wk = w.copy()
        wk.iloc[rows] = np.roll(block, int(k), axis=0)
        v = _metric(evaluate_weights(wk), metric, ppy)
        if v is None or (isinstance(v, float) and math.isnan(v)):
            undefined += 1
            exceed += 1
            continue
        vals.append(v)
        exceed += int(v >= observed)
    p = (1 + exceed) / (1 + int(n))
    q = np.quantile(vals, [0.05, 0.5, 0.95]).tolist() if vals else [None, None, None]
    return {"p": p, "n": int(n), "n_exceed": exceed, "n_undefined": undefined, "observed": observed,
            "min_offset": lo, "max_offset": hi, "placebo_q05": q[0], "placebo_median": q[1],
            "placebo_q95": q[2], "metric": metric, "seed": int(seed)}


class PlaceboGate(Gate):
    name = "placebo"

    def after_run(self, ctx, run, result):
        cfg = (run.spec.get("validation") or {}).get("placebo")
        if cfg is None:
            return None
        a = run.artifacts
        w, ev, win = a.get("weights"), a.get("evaluate_weights"), a.get("eval_window")
        if w is None or ev is None or win is None:
            return GateResult(self.name, ERROR, "no sealed weights to shift (run failed or the pipeline "
                                                "does not provide weights/evaluate_weights)")
        metric = str(cfg.get("metric", "sharpe"))
        if metric not in ("sharpe", "mean"):
            return GateResult(self.name, ERROR, f"placebo.metric must be sharpe or mean, not {metric}")
        ppy = a.get("periods_per_year", 252)
        observed = _metric(ev(w), metric, ppy)
        if observed is None:
            return GateResult(self.name, ERROR, f"observed {metric} undefined")
        start, end = win
        idx = w.index
        mask = (idx >= start) & ((idx <= end) if end is not None else True)
        out = circular_shift_placebo(w, ev, mask, observed, n=int(cfg.get("n", 1000)),
                                     seed=int(cfg.get("seed", 0)), metric=metric, ppy=ppy,
                                     min_shift=float(cfg.get("min_shift", 0.1)),
                                     min_block=int(cfg.get("min_block", 20)))
        if out.get("p") is None:
            return GateResult(self.name, ERROR, f"placebo undefined: {out.get('reason')}", out)
        if out["n_undefined"] > out["n"] / 2:
            return GateResult(self.name, ERROR, f"{out['n_undefined']} of {out['n']} placebo metrics undefined", out)
        thr = float(cfg.get("max_p", 0.05))
        run.metrics["placebo_p"] = out["p"]
        return GateResult(self.name, PASS if out["p"] <= thr else FAIL,
                          f"circular-shift placebo p={out['p']:.4f} (<= {thr}); observed {metric} "
                          f"{observed:.4g} vs placebo median {out['placebo_median']}", out)


def _import_arch():
    try:
        from arch.bootstrap import SPA, RealityCheck, StepM, optimal_block_length
    except ImportError:
        return None
    return SPA, RealityCheck, StepM, optimal_block_length


def reality_check_tests(model_returns, benchmark_returns, tests=("spa", "rc", "stepm"), size=0.05,
                        reps=1000, seed=0, block_size=None):
    """Run SPA / Reality Check / StepM on net returns (higher is better). Raises ImportError
    without arch. Returns dict with p-values, superior models and the block size used."""
    arch = _import_arch()
    if arch is None:
        raise ImportError(ARCH_MISSING)
    SPA, RealityCheck, StepM, optimal_block_length = arch
    models = pd.DataFrame(model_returns)
    bench = pd.Series(benchmark_returns, index=models.index) if np.ndim(benchmark_returns) else \
        pd.Series(float(benchmark_returns), index=models.index)
    both = pd.concat([models, bench.rename("__bench__")], axis=1).dropna(how="any")
    if len(both) < 30:
        raise ValueError(f"only {len(both)} complete observations (need >= 30)")
    model_loss = -both.drop(columns="__bench__")
    bench_loss = -both["__bench__"]
    if block_size is None:
        diff = model_loss.sub(bench_loss, axis=0)
        bl = optimal_block_length(diff.to_numpy() if diff.shape[1] > 1 else diff.iloc[:, 0].to_numpy())
        b = float(np.nanmean(bl["stationary"].to_numpy(dtype=float)))
        block_size = int(min(max(round(b), 1), len(both))) if math.isfinite(b) else 1
    block_size = int(block_size)
    out = {"n_obs": int(len(both)), "n_models": int(model_loss.shape[1]), "block_size": block_size,
           "reps": int(reps), "seed": int(seed), "bootstrap": "stationary"}
    kw = dict(block_size=block_size, reps=int(reps), bootstrap="stationary", seed=int(seed))
    if "spa" in tests:
        spa = SPA(bench_loss, model_loss, studentize=True, **kw)
        spa.compute()
        out["spa_p"] = float(spa.pvalues["consistent"])
        out["spa_pvalues"] = {k: float(v) for k, v in spa.pvalues.items()}
    if "rc" in tests:
        rc = RealityCheck(bench_loss, model_loss, studentize=False, **kw)
        rc.compute()
        out["rc_p"] = float(rc.pvalues["upper"])
    if "stepm" in tests:
        st = StepM(bench_loss, model_loss, size=float(size), studentize=True, **kw)
        st.compute()
        out["stepm_superior"] = [str(x) for x in st.superior_models]
    return out


class RealityCheckGate(Gate):
    name = "reality_check"

    def after_run(self, ctx, run, result):
        cfg = (run.spec.get("validation") or {}).get("reality_check")
        if cfg is None:
            return None
        tests = [str(t) for t in cfg.get("tests", ["spa", "rc", "stepm"])]
        bad = set(tests) - {"spa", "rc", "stepm"}
        if bad or not tests:
            return GateResult(self.name, ERROR, f"reality_check.tests must be a non-empty subset of "
                                                f"[spa, rc, stepm] (got {tests})")
        if _import_arch() is None:
            return GateResult(self.name, ERROR, ARCH_MISSING)
        rf = run.artifacts.get("returns_frame")
        if rf is None:
            return GateResult(self.name, ERROR, "no returns to test")
        base_name = cfg_name(dict(run.spec["strategy"].get("params") or {}))
        m = trial_matrix(run) if run.artifacts.get("param_grid") else None
        models = pd.DataFrame(m) if m is not None else pd.DataFrame(index=rf.index)
        if base_name not in models.columns:
            models[base_name] = rf["return"]
        bname = str(cfg.get("benchmark", "zero"))
        if bname == "zero":
            bench = pd.Series(0.0, index=models.index)
        elif bname == "asset":
            bench = run.artifacts.get("benchmark_returns")
            if bench is None:
                return GateResult(self.name, ERROR, "no benchmark returns available")
            bench = pd.Series(bench).reindex(models.index)
        else:
            return GateResult(self.name, ERROR, f"reality_check.benchmark must be zero or asset, not {bname}")
        size = float(cfg.get("max_p", 0.05))
        try:
            out = reality_check_tests(models, bench, tests, size, int(cfg.get("reps", 1000)),
                                      int(cfg.get("seed", 0)), cfg.get("block_size"))
        except (ValueError, ImportError) as exc:
            return GateResult(self.name, ERROR, f"reality check undefined: {exc}")
        out["benchmark"], out["sealed_config"] = bname, base_name
        fails, parts = [], []
        for key, label in (("spa_p", "SPA"), ("rc_p", "RC")):
            if key in out:
                run.metrics[key] = out[key]
                parts.append(f"{label} p={out[key]:.4f}")
                if not out[key] <= size:
                    fails.append(label)
        if "stepm" in tests:
            sup = out["stepm_superior"]
            run.metrics["stepm_n_superior"] = len(sup)
            parts.append(f"StepM superior {len(sup)}/{out['n_models']}")
            if base_name not in sup:
                fails.append("StepM")
        detail = f"{', '.join(parts)} (<= {size}) vs {bname} benchmark, block {out['block_size']}"
        return GateResult(self.name, FAIL if fails else PASS,
                          detail + (f"; failed: {', '.join(fails)}" if fails else ""), out)


def apply(ctx, config):
    ctx.register("gate", "placebo", PlaceboGate())
    ctx.register("gate", "reality_check", RealityCheckGate())
