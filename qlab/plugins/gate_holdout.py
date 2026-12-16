"""gate.holdout - in-sample runs must not touch the holdout window."""
import pandas as pd

from qlab.core import integrity
from qlab.core.types import ERROR, PASS, Gate, GateResult


class HoldoutGate(Gate):
    name = "holdout"

    def after_run(self, ctx, run, result):
        hs = run.lab.settings.get("holdout_start")
        last = run.data_range.get("last_bar")
        first_eval = run.data_range.get("eval_start")
        if not hs:
            return GateResult(self.name, PASS, "no holdout configured for this lab")
        hs_ts = pd.Timestamp(hs, tz="UTC")
        if run.phase == "insample":
            if last is not None and pd.Timestamp(last) >= hs_ts:
                return GateResult(self.name, ERROR, f"in-sample data reached {last} (holdout starts {hs})")
            return GateResult(self.name, PASS, f"no bar on/after {hs} was loaded")
        try:
            integrity.load_sealed(run.lab, run.hypothesis_id, "holdout")
        except integrity.IntegrityError as exc:
            return GateResult(self.name, ERROR, str(exc))
        if first_eval is not None and pd.Timestamp(first_eval) < hs_ts:
            return GateResult(self.name, ERROR, "holdout evaluation started before the holdout boundary")
        return GateResult(self.name, PASS, "holdout opened under a valid seal")


def apply(ctx, config):
    ctx.register("gate", "holdout", HoldoutGate())
