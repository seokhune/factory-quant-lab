"""gate.dsr_holm - attempt-aware Deflated Sharpe Ratio at run time.

The number of trials N fed to the DSR follows ``lab.dsr_trials``:

* ``raw``       N = every sealed in-sample hypothesis in the ledger (v1 behaviour).
* ``grid``      (default) N = sealed attempts - 1 + effective trials of this hypothesis'
                sealed param grid. Correlated grid configurations are clustered, so 9 near-
                identical lookbacks count less than 9, but never less than the raw attempts.
* ``effective`` N = correlation-clustered count over the stored returns of every in-sample
                trial in the lab (all grids included), plus every sealed attempt with no stored
                returns (each counted as independent, conservative).

Clustering: average linkage, merge while mean pairwise correlation >= ``lab.trial_cluster_rho``.
Whatever the mode, every attempt the ledger recorded beyond the sealed ones (drafts that were
shown, parameter variants of a draft, exploratory runs: ``integrity.lab_attempts``) is added to
N as one independent trial, so N is never below the mode's count. The gate data carries the
"evaporation curve" (DSR as a function of N).
The dashboard recomputes DSR with the current lab state and applies Holm across hypotheses.
"""
from qlab.core import integrity, stats, summary
from qlab.core.types import ERROR, FAIL, PASS, Gate, GateResult
from qlab.plugins._validation_common import trial_matrix


class DsrGate(Gate):
    name = "dsr_holm"

    def after_run(self, ctx, run, result):
        m = run.metrics
        if not m:
            return GateResult(self.name, ERROR, "no metrics to deflate")
        lab = run.lab
        ledger = integrity.Ledger(lab.ledger_path)
        mode = str(lab.settings.get("dsr_trials", "grid"))
        rho = float(lab.settings.get("trial_cluster_rho", 0.5))
        grid_m = trial_matrix(run) if run.artifacts.get("param_grid") else None
        grid_eff = stats.effective_trials(grid_m, rho)["n_eff"] if grid_m is not None and grid_m.shape[1] > 1 else 1
        m["grid_trials_eff"] = grid_eff
        m["grid_trials_raw"] = int(grid_m.shape[1]) if grid_m is not None else 1
        grid_srs = []
        if grid_m is not None:
            for c in grid_m.columns:
                r = grid_m[c].dropna()
                sd = float(r.std(ddof=1)) if len(r) > 2 else 0.0
                grid_srs.append(float(r.mean()) / sd if sd > 0 else None)
        if run.phase == "insample":
            raw = integrity.attempt_count(lab)
            trial_srs = [e["payload"]["stats"].get("sr_per_period") for e in ledger.find("run", phase="insample")]
            if mode == "raw":
                n_trials = raw
            elif mode == "effective":
                eff = summary.effective_lab_trials(lab, extra=grid_m if grid_m is not None else
                                                   run.artifacts.get("returns_frame"),
                                                   exclude=run.hypothesis_id, rho=rho)
                n_trials = max(eff["n_eff"], 1)
                m["trial_clusters"] = eff["n_eff"]
            else:
                n_trials = max(raw - 1 + grid_eff, raw)
            # attempts the ledger recorded beyond the sealed ones (drafts shown, variants,
            # exploratory runs; see integrity.lab_attempts) each count as one more trial
            la = integrity.lab_attempts(lab)
            extra = int(la["unsealed"])
            n_trials += extra
            m["n_trials_raw"] = raw - 1 + m["grid_trials_raw"] + extra
            m["n_attempts_ledger"] = la["total"]
            m["n_attempts_unsealed"] = extra
        else:  # a holdout is one confirmatory test of an already-chosen hypothesis
            n_trials, trial_srs = 1, []
            m["n_trials_raw"] = 1
        trial_srs = trial_srs + (grid_srs if grid_srs else [m.get("sr_per_period")])
        d = stats.deflated_sharpe(m.get("sr_per_period"), m.get("n_obs") or 0, m.get("skew"),
                                  m.get("kurtosis"), n_trials, trial_srs)
        m["dsr"], m["sr0"], m["n_trials"] = d["dsr"], d["sr0"], d["n_trials"]
        m["psr"] = stats.psr(m.get("sr_per_period"), 0.0, m.get("n_obs") or 0, m.get("skew"), m.get("kurtosis"))
        thr = float(lab.settings.get("dsr_threshold", 0.95))
        d["mode"] = mode
        d["evaporation"] = stats.dsr_evaporation(m.get("sr_per_period"), m.get("n_obs") or 0, m.get("skew"),
                                                 m.get("kurtosis"), trial_srs, n_trials)
        if d["dsr"] is None:
            return GateResult(self.name, ERROR, "DSR undefined (too few observations or zero variance)", d)
        status = PASS if d["dsr"] >= thr else FAIL
        return GateResult(self.name, status,
                          f"DSR {d['dsr']:.3f} vs {thr} with N={n_trials} trials ({mode}; raw {m['n_trials_raw']})", d)


def apply(ctx, config):
    ctx.register("gate", "dsr_holm", DsrGate())
