"""gate.walk_forward - walk-forward out-of-sample check (configured in ``validation.walk_forward``).

For each split the configuration with the best training Sharpe (from the sealed
``validation.param_grid``; the single sealed config if there is no grid) is scored on the
following test window only. Test windows never overlap and always follow their training window.

Sealed config keys: n_splits (5), mode anchored|rolling (anchored), min_train_bars (504),
train_bars (rolling only), min_oos_sharpe (0.0), min_positive_folds (0.5).
PASS needs stitched OOS Sharpe >= min_oos_sharpe AND share of folds with positive OOS
Sharpe >= min_positive_folds. Undefined values are ERROR.
"""
import pandas as pd

from qlab.core.types import ERROR, FAIL, PASS, Gate, GateResult
from qlab.core.validation import walk_forward_splits
from qlab.plugins._validation_common import pick_best, sharpe, trial_matrix


class WalkForwardGate(Gate):
    name = "walk_forward"

    def after_run(self, ctx, run, result):
        cfg = (run.spec.get("validation") or {}).get("walk_forward")
        if cfg is None:
            return None
        m = trial_matrix(run)
        if m is None or not len(m):
            return GateResult(self.name, ERROR, "no returns to validate")
        ppy = run.artifacts["periods_per_year"]
        splits = walk_forward_splits(len(m), int(cfg.get("n_splits", 5)), int(cfg.get("min_train_bars", 504)),
                                     cfg.get("mode", "anchored"), int(cfg.get("train_bars", 0)))
        if not splits:
            return GateResult(self.name, ERROR, "not enough bars for the sealed walk-forward settings")
        oos, folds = [], []
        for tr, te in splits:
            name = pick_best(m, tr, ppy)
            if name is None:
                return GateResult(self.name, ERROR, "training Sharpe undefined in a fold")
            seg = m[name].iloc[te]
            oos.append(seg)
            folds.append({"train": [str(m.index[tr[0]].date()), str(m.index[tr[-1]].date())],
                          "test": [str(m.index[te[0]].date()), str(m.index[te[-1]].date())],
                          "chosen": name, "oos_sharpe": sharpe(seg, ppy)})
        stitched = pd.concat(oos)
        s = sharpe(stitched, ppy)
        fs = [f["oos_sharpe"] for f in folds]
        if s is None or any(x is None for x in fs):
            return GateResult(self.name, ERROR, "OOS Sharpe undefined", {"folds": folds})
        pos = sum(1 for x in fs if x > 0) / len(fs)
        need_s, need_p = float(cfg.get("min_oos_sharpe", 0.0)), float(cfg.get("min_positive_folds", 0.5))
        run.metrics["wf_oos_sharpe"] = s
        run.metrics["wf_positive_folds"] = pos
        ok = s >= need_s and pos >= need_p
        return GateResult(self.name, PASS if ok else FAIL,
                          f"stitched OOS Sharpe {s:.3f} (>= {need_s}), positive folds {pos:.0%} (>= {need_p:.0%}), "
                          f"{len(folds)} folds", {"folds": folds, "oos_sharpe": s, "positive_folds": pos})


def apply(ctx, config):
    ctx.register("gate", "walk_forward", WalkForwardGate())
