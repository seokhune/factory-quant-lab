"""gate.pbo - Probability of Backtest Overfitting via CSCV (``validation.pbo``).

Bailey, Borwein, Lopez de Prado & Zhu (2017). Uses the eval-window returns of every
configuration in the sealed ``validation.param_grid`` (at least 2). Sealed config keys:
n_blocks (16, even), max_pbo (0.5). PASS needs PBO <= max_pbo; undefined PBO is ERROR.
"""
from qlab.core import stats
from qlab.core.types import ERROR, FAIL, PASS, Gate, GateResult
from qlab.plugins._validation_common import trial_matrix


class PboGate(Gate):
    name = "pbo"

    def after_run(self, ctx, run, result):
        cfg = (run.spec.get("validation") or {}).get("pbo")
        if cfg is None:
            return None
        m = trial_matrix(run)
        if m is None or m.shape[1] < 2:
            return GateResult(self.name, ERROR, "PBO needs at least 2 configurations in validation.param_grid")
        out = stats.pbo_cscv(m, int(cfg.get("n_blocks", 16)))
        if out["pbo"] is None:
            return GateResult(self.name, ERROR, f"PBO undefined: {out.get('reason')}")
        thr = float(cfg.get("max_pbo", 0.5))
        run.metrics["pbo"] = out["pbo"]
        data = {k: out[k] for k in ("pbo", "n_configs", "n_splits", "logit_median")}
        return GateResult(self.name, PASS if out["pbo"] <= thr else FAIL,
                          f"PBO {out['pbo']:.3f} (<= {thr}) over {out['n_splits']} CSCV splits, "
                          f"{out['n_configs']} configs", data)


def apply(ctx, config):
    ctx.register("gate", "pbo", PboGate())
