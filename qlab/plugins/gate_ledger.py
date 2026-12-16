"""gate.ledger - the hash chain must be intact and this seal's run token unused."""
from qlab.core import integrity
from qlab.core.types import ERROR, PASS, Gate, GateResult


class LedgerGate(Gate):
    name = "ledger"

    def before_run(self, ctx, run):
        ledger = integrity.Ledger(run.lab.ledger_path)
        problems = ledger.verify()
        if problems:
            return GateResult(self.name, ERROR, "; ".join(problems))
        token = run.seal_event["payload"]["run_token"]
        if any(e["payload"].get("run_token") == token for e in ledger.find("run")):
            return GateResult(self.name, ERROR, "run token already consumed")
        return GateResult(self.name, PASS, f"chain intact, head {ledger.head()[:16]}...",
                          {"ledger_head": ledger.head()})


def apply(ctx, config):
    ctx.register("gate", "ledger", LedgerGate())
