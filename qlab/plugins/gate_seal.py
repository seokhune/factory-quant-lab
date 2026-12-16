"""gate.seal - the run must use an intact, ledger-recorded seal."""
from qlab.core import integrity
from qlab.core.types import ERROR, PASS, Gate, GateResult


class SealGate(Gate):
    name = "seal"

    def before_run(self, ctx, run):
        try:
            _, h, _ = integrity.load_sealed(run.lab, run.hypothesis_id, run.phase)
        except integrity.IntegrityError as exc:
            return GateResult(self.name, ERROR, str(exc))
        if h != run.seal_hash:
            return GateResult(self.name, ERROR, "seal changed during the run")
        return GateResult(self.name, PASS, f"sha256 {h[:16]}...", {"seal_hash": h})


def apply(ctx, config):
    ctx.register("gate", "seal", SealGate())
