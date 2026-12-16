"""gate.dsr_holm - attempt-aware Deflated Sharpe Ratio at run time.

N = every sealed in-sample hypothesis in the ledger (all attempts, any outcome).
The dashboard re-computes DSR with the *current* N and applies Holm across
hypotheses, so verdicts get stricter as more ideas are tried.
"""
from qlab.core import integrity, stats
from qlab.core.types import ERROR, FAIL, PASS, Gate, GateResult


class DsrGate(Gate):
    name = "dsr_holm"

    def after_run(self, ctx, run, result):
        m = run.metrics
        if not m:
            return GateResult(self.name, ERROR, "no metrics to deflate")
        ledger = integrity.Ledger(run.lab.ledger_path)
        if run.phase == "insample":
            n_trials = integrity.attempt_count(run.lab)
            trial_srs = [e["payload"]["stats"].get("sr_per_period") for e in ledger.find("run", phase="insample")]
        else:  # a holdout is one confirmatory test of an already-chosen hypothesis
            n_trials, trial_srs = 1, []
        trial_srs = trial_srs + [m.get("sr_per_period")]
        d = stats.deflated_sharpe(m.get("sr_per_period"), m.get("n_obs") or 0, m.get("skew"),
                                  m.get("kurtosis"), n_trials, trial_srs)
        m["dsr"], m["sr0"], m["n_trials"] = d["dsr"], d["sr0"], d["n_trials"]
        m["psr"] = stats.psr(m.get("sr_per_period"), 0.0, m.get("n_obs") or 0, m.get("skew"), m.get("kurtosis"))
        thr = float(run.lab.settings.get("dsr_threshold", 0.95))
        if d["dsr"] is None:
            return GateResult(self.name, ERROR, "DSR undefined (too few observations or zero variance)", d)
        status = PASS if d["dsr"] >= thr else FAIL
        return GateResult(self.name, status, f"DSR {d['dsr']:.3f} vs {thr} with N={n_trials} attempts", d)


def apply(ctx, config):
    ctx.register("gate", "dsr_holm", DsrGate())
