"""gate.universe_pit - point-in-time universe / survivorship check (required for multi-asset).

ERROR when an asset is a member on a date but its data has already ended (a delisting was
dropped), when a strategy put weight on a non-member, or when no membership rule was sealed.
The engine also forces non-member weights to 0, so this gate reports rather than repairs.
"""
from qlab.core import universe as uni
from qlab.core.types import ERROR, PASS, Gate, GateResult


class UniversePitGate(Gate):
    name = "universe_pit"

    def after_run(self, ctx, run, result):
        if not uni.is_multi(run.spec):
            return None
        bars = run.artifacts.get("bars")
        if bars is None:
            return GateResult(self.name, ERROR, "no aligned universe was loaded")
        surv = run.spec["universe"].get("survivorship") or {}
        if not (surv.get("membership") or surv.get("static")):
            return GateResult(self.name, ERROR, "no survivorship rule sealed")
        probs = uni.survivorship_problems(bars)
        off = run.artifacts.get("nonmember_weight_rows", 0)
        if off:
            probs.append(f"strategy proposed weight for non-members on {off} rows (forced to 0 by the engine)")
        cov = uni.coverage(bars)
        data = {"coverage": cov, "rule": "membership" if surv.get("membership") else "static"}
        if probs:
            return GateResult(self.name, ERROR, "; ".join(probs), data)
        kind = f"membership file {surv['membership']}" if surv.get("membership") else "static list (reason sealed)"
        return GateResult(self.name, PASS, f"{len(cov)} assets, {kind}, no data ends inside membership", data)


def apply(ctx, config):
    ctx.register("gate", "universe_pit", UniversePitGate())
