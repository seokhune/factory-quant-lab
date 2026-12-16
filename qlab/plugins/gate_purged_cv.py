"""gate.purged_cv - purged and embargoed K-fold cross-validation (``validation.purged_cv``).

Each fold is a contiguous test block. Training rows whose label window [i, i + label_horizon]
overlaps the test block are purged, and ``embargo_bars`` rows after the block are dropped, so
rolling-window features computed on test data cannot leak into training scores. The best
training configuration of the sealed param grid is scored on the test block.

Sealed config keys: k (5), label_horizon (2 = decision lag + 1 bar), embargo_bars (21),
min_mean_sharpe (0.0). PASS needs mean test-fold Sharpe >= min_mean_sharpe and zero leakage.
"""
import numpy as np

from qlab.core.types import ERROR, FAIL, PASS, Gate, GateResult
from qlab.core.validation import leakage, purged_kfold_splits
from qlab.plugins._validation_common import pick_best, sharpe, trial_matrix


class PurgedCvGate(Gate):
    name = "purged_cv"

    def after_run(self, ctx, run, result):
        cfg = (run.spec.get("validation") or {}).get("purged_cv")
        if cfg is None:
            return None
        m = trial_matrix(run)
        if m is None or not len(m):
            return GateResult(self.name, ERROR, "no returns to validate")
        ppy = run.artifacts["periods_per_year"]
        h, e = int(cfg.get("label_horizon", 2)), int(cfg.get("embargo_bars", 21))
        splits = purged_kfold_splits(len(m), int(cfg.get("k", 5)), h, e)
        if not splits:
            return GateResult(self.name, ERROR, "not enough bars for the sealed K")
        leaks = leakage(splits, h, e)
        if leaks:
            return GateResult(self.name, ERROR, f"{leaks} leaking training rows")
        folds = []
        for tr, te in splits:
            name = pick_best(m, tr, ppy)
            s = sharpe(m[name].iloc[te], ppy) if name else None
            folds.append({"test": [str(m.index[te[0]].date()), str(m.index[te[-1]].date())],
                          "n_train": int(len(tr)), "chosen": name, "test_sharpe": s})
        vals = [f["test_sharpe"] for f in folds]
        if any(v is None for v in vals):
            return GateResult(self.name, ERROR, "test Sharpe undefined in a fold", {"folds": folds})
        mean = float(np.mean(vals))
        need = float(cfg.get("min_mean_sharpe", 0.0))
        run.metrics["cv_mean_sharpe"] = mean
        return GateResult(self.name, PASS if mean >= need else FAIL,
                          f"mean purged-CV test Sharpe {mean:.3f} (>= {need}), k={len(folds)}, "
                          f"horizon {h}, embargo {e}, leakage 0", {"folds": folds, "mean_sharpe": mean})


def apply(ctx, config):
    ctx.register("gate", "purged_cv", PurgedCvGate())
