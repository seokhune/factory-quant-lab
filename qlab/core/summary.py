"""Lab-wide corrected verdicts (attempt-aware DSR + Holm). Read-only."""
from __future__ import annotations

import json
from typing import Any, Dict

from . import integrity, stats
from .lab import Lab, required_gates_for
from .types import ERROR, FAIL, PASS


def effective_verdict(run_event: dict, result: dict, tampered: bool, spec: dict = None) -> str:
    """A run can only count as PASS if every required gate ran and nothing was tampered.

    ``spec`` should be the sealed spec (required gates depend on it); the result's own copy is
    only a fallback."""
    if tampered or result is None:
        return ERROR
    seen = set(run_event["payload"].get("gates_seen") or [])
    if not set(required_gates_for(spec if spec is not None else result.get("spec"))) <= seen:
        return ERROR
    v = result.get("verdict")
    return v if v in (PASS, FAIL, ERROR) else ERROR


def _trial_frame(lab: Lab, hid: str):
    """Stored in-sample trial returns of one hypothesis: its grid if any, else its return series."""
    import pandas as pd
    d = lab.result_dir(hid, "insample")
    try:
        if (d / "trials.csv").exists():
            f = pd.read_csv(d / "trials.csv", index_col=0, parse_dates=True)
            return f.add_prefix(f"{hid}:")
        if (d / "series.csv").exists():
            f = pd.read_csv(d / "series.csv", index_col=0, parse_dates=True)
            if "return" in f and f["return"].notna().sum() > 2:
                return f[["return"]].rename(columns={"return": f"{hid}"})
    except Exception:
        return None
    return None


def effective_lab_trials(lab: Lab, extra=None, exclude: str = None, rho: float = 0.5) -> Dict[str, Any]:
    """Correlation-clustered trial count over every sealed in-sample attempt in the lab.

    Attempts without stored returns (not run, or ERROR before returns) count as independent."""
    import pandas as pd
    ledger = integrity.Ledger(lab.ledger_path)
    frames, unknown = [], 0
    for e in ledger.find("seal", phase="insample"):
        hid = e["hypothesis_id"]
        if hid == exclude:
            continue
        f = _trial_frame(lab, hid)
        if f is None:
            unknown += 1
        else:
            frames.append(f)
    if extra is not None:
        frames.append(pd.DataFrame(extra).add_prefix("current:"))
    elif exclude is not None:
        unknown += 1
    if frames:
        allf = pd.concat(frames, axis=1)
        allf.index = pd.to_datetime(allf.index, utc=True)
        allf = allf.groupby(level=0).first() if allf.index.has_duplicates else allf
        res = stats.effective_trials(allf, rho)
    else:
        res = {"n_eff": 0, "n_raw": 0, "clusters": [], "n_eff_eigen": None}
    res["n_eff"] += unknown
    res["n_unknown"] = unknown
    return res


def lab_summary(lab: Lab) -> Dict[str, Any]:
    check = integrity.verify_lab(lab)
    ledger = integrity.Ledger(lab.ledger_path)
    ents = ledger.entries() if not any("not valid JSON" in p for p in check["problems"]) else []
    alpha = float(lab.settings.get("alpha", 0.05))
    thr = float(lab.settings.get("dsr_threshold", 0.95))
    n_attempts = check["attempts"]
    att_broken = False
    try:  # drafts shown, variants and exploratory runs recorded in the ledger count as attempts too
        lab_att = integrity.lab_attempts(lab)
    except Exception:  # trial count unknown: nothing can be a corrected PASS (see below)
        lab_att, att_broken = {"total": n_attempts, "unsealed": 0}, True
    extra = int(lab_att.get("unsealed") or 0)
    insample_runs = [e for e in ents if e["event"] == "run" and e["phase"] == "insample"]
    trial_srs = [e["payload"]["stats"].get("sr_per_period") for e in insample_runs]
    rows: Dict[str, dict] = {}
    for e in ents:
        if e["event"] == "seal" and e["phase"] == "insample":
            rows[e["hypothesis_id"]] = {"id": e["hypothesis_id"], "attempt_no": e["payload"]["attempt_no"],
                                        "seal_hash": e["payload"]["seal_hash"], "sealed_at": e["ts"],
                                        "title": None, "insample": None, "holdout": None}
    for hid, row in rows.items():
        try:
            doc = json.loads(lab.sealed_path(hid, "insample").read_text(encoding="utf-8"))
            row["title"] = doc["spec"].get("title")
        except Exception:
            row["title"] = None
        for phase in ("insample", "holdout"):
            ev = next((e for e in ents if e["event"] == "run" and e["hypothesis_id"] == hid
                       and e["phase"] == phase), None)
            if ev is None:
                continue
            tampered = any(f"('{hid}', '{phase}')" in p or f"results/{hid}/{phase}" in p
                           or f"sealed/{hid}/" in p for p in check["problems"])
            try:
                res = json.loads((lab.result_dir(hid, phase) / "result.json").read_text(encoding="utf-8"))
            except Exception:
                res = None
            try:
                sealed_spec = json.loads(lab.sealed_path(hid, phase).read_text(encoding="utf-8"))["spec"]
            except Exception:
                sealed_spec = None
            if sealed_spec is None:
                tampered = True
            row[phase] = {"raw": effective_verdict(ev, res, tampered, sealed_spec), "result": res, "event": ev}
    mode = str(lab.settings.get("dsr_trials", "grid"))
    rho = float(lab.settings.get("trial_cluster_rho", 0.5))
    lab_eff = effective_lab_trials(lab, rho=rho)["n_eff"] if mode == "effective" and rows else None
    pvals = {}
    for hid, row in rows.items():
        r = row["insample"]
        if r and r["result"]:
            m = r["result"]["metrics"]
            if mode == "raw":
                n_now = n_attempts
            elif mode == "effective":
                n_now = max(lab_eff or 1, 1)
            else:
                n_now = max(n_attempts - 1 + int(m.get("grid_trials_eff") or 1), n_attempts)
            n_now += extra
            r["n_trials_now"] = n_now
            d = stats.deflated_sharpe(m.get("sr_per_period"), m.get("n_obs") or 0, m.get("skew"),
                                      m.get("kurtosis"), n_now, trial_srs)
            r["dsr_now"] = d["dsr"]
            r["evaporation"] = stats.dsr_evaporation(m.get("sr_per_period"), m.get("n_obs") or 0, m.get("skew"),
                                                     m.get("kurtosis"), trial_srs, n_now)
            p = stats.psr(m.get("sr_per_period"), 0.0, m.get("n_obs") or 0, m.get("skew"), m.get("kurtosis"))
            pvals[hid] = None if p is None else 1.0 - p
    h = stats.holm(pvals, alpha)
    for hid, row in rows.items():
        r = row["insample"]
        if not r:
            row["corrected"] = "PENDING"
            continue
        r["holm"] = h.get(hid)
        if r["raw"] == ERROR:
            row["corrected"] = ERROR
        elif r["raw"] == FAIL:
            row["corrected"] = FAIL
        elif r.get("dsr_now") is None or not (r.get("holm") or {}).get("reject"):
            row["corrected"] = FAIL if r.get("dsr_now") is not None else ERROR
        elif r["dsr_now"] < thr:
            row["corrected"] = FAIL
        else:
            row["corrected"] = ERROR if att_broken else PASS
    return {"check": check, "attempts": max(int(lab_att.get("total") or 0), n_attempts),
            "sealed_attempts": n_attempts, "unsealed_attempts": extra, "alpha": alpha, "dsr_threshold": thr,
            "dsr_trials": mode, "effective_trials": lab_eff,
            "hypotheses": list(rows.values())}
