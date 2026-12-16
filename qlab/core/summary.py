"""Lab-wide corrected verdicts (attempt-aware DSR + Holm). Read-only."""
from __future__ import annotations

import json
from typing import Any, Dict

from . import integrity, stats
from .lab import REQUIRED_GATES, Lab
from .types import ERROR, FAIL, PASS


def effective_verdict(run_event: dict, result: dict, tampered: bool) -> str:
    """A run can only count as PASS if every required gate ran and nothing was tampered."""
    if tampered or result is None:
        return ERROR
    seen = set(run_event["payload"].get("gates_seen") or [])
    if not set(REQUIRED_GATES) <= seen:
        return ERROR
    v = result.get("verdict")
    return v if v in (PASS, FAIL, ERROR) else ERROR


def lab_summary(lab: Lab) -> Dict[str, Any]:
    check = integrity.verify_lab(lab)
    ledger = integrity.Ledger(lab.ledger_path)
    ents = ledger.entries() if not any("not valid JSON" in p for p in check["problems"]) else []
    alpha = float(lab.settings.get("alpha", 0.05))
    thr = float(lab.settings.get("dsr_threshold", 0.95))
    n_attempts = check["attempts"]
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
            row[phase] = {"raw": effective_verdict(ev, res, tampered), "result": res, "event": ev}
    pvals = {}
    for hid, row in rows.items():
        r = row["insample"]
        if r and r["result"]:
            m = r["result"]["metrics"]
            d = stats.deflated_sharpe(m.get("sr_per_period"), m.get("n_obs") or 0, m.get("skew"),
                                      m.get("kurtosis"), n_attempts, trial_srs)
            r["dsr_now"] = d["dsr"]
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
            row["corrected"] = PASS
    return {"check": check, "attempts": n_attempts, "alpha": alpha, "dsr_threshold": thr,
            "hypotheses": list(rows.values())}
