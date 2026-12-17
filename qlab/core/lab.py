"""Lab root discovery, lab.yaml loading and canonical paths."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

import yaml

DEFAULT_CONFIG = {
    "lab": {
        "holdout_start": None,      # ISO date; data on/after it is refused until a holdout seal exists
        "holdout_end": None,        # None = up to the latest bar
        "alpha": 0.05,              # family-wise error rate for Holm
        "dsr_threshold": 0.95,      # minimum Deflated Sharpe Ratio for a corrected PASS
        "default_costs": {"fee_bps": 10.0, "slippage_bps": 5.0},
        "max_missing_fraction": 0.01,
        "dsr_trials": "grid",       # raw | grid | effective  (see docs/multi-asset.md)
        "trial_cluster_rho": 0.5,   # correlation above which trials count as one effective trial
        "default_cost_models": {},  # per asset class: fee_bps, slippage_bps, borrow/funding bps p.a.
    },
    "plugins": [],
    "discover_entry_points": False,
    "config": {},
}

REQUIRED_GATES = ("seal", "ledger", "holdout", "dsr_holm")
VALIDATION_GATES = ("walk_forward", "purged_cv", "pbo")


def required_gates_for(spec: Optional[dict]) -> tuple:
    """Required gates for one sealed spec: the four core gates, plus ``universe_pit`` for every
    multi-asset universe, plus every validation gate the hypothesis configured before sealing
    (built-in or plugin: every key under ``validation`` except ``param_grid`` names a gate)."""
    req = list(REQUIRED_GATES)
    if not isinstance(spec, dict):
        return tuple(req)
    u = spec.get("universe")
    if isinstance(u, dict) and "assets" in u:
        req.append("universe_pit")
    v = spec.get("validation") or {}
    for g in VALIDATION_GATES:
        if g in v:
            req.append(g)
    # plugin validation gates (any other key under ``validation``) are required the same way
    req.extend(sorted(g for g in v if g != "param_grid" and g not in VALIDATION_GATES))
    return tuple(req)


class LabError(RuntimeError):
    pass


def find_root(start: Optional[os.PathLike] = None) -> Path:
    env = os.environ.get("QLAB_ROOT")
    if env:
        return Path(env).resolve()
    p = Path(start or os.getcwd()).resolve()
    for cand in [p, *p.parents]:
        if (cand / "lab.yaml").is_file():
            return cand
    raise LabError("no lab.yaml found in this folder or its parents (set QLAB_ROOT or cd into the lab)")


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Lab:
    def __init__(self, root: os.PathLike) -> None:
        self.root = Path(root).resolve()
        cfg_path = self.root / "lab.yaml"
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
        self.config = _merge(DEFAULT_CONFIG, raw or {})

    # paths -------------------------------------------------------------
    @property
    def hypotheses_dir(self) -> Path:
        return self.root / "hypotheses"

    @property
    def sealed_dir(self) -> Path:
        return self.root / "sealed"

    @property
    def ledger_path(self) -> Path:
        return self.root / "ledger" / "ledger.jsonl"

    @property
    def results_dir(self) -> Path:
        return self.root / "results"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    def draft_path(self, hid: str) -> Path:
        return self.hypotheses_dir / f"{hid}.yaml"

    def sealed_path(self, hid: str, phase: str) -> Path:
        return self.sealed_dir / hid / f"{phase}.json"

    def result_dir(self, hid: str, phase: str) -> Path:
        return self.results_dir / hid / phase

    def report_path(self, hid: str) -> Path:
        return self.reports_dir / hid / "report.html"

    # settings ----------------------------------------------------------
    @property
    def settings(self) -> dict:
        return self.config["lab"]

    def resolve(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else (self.root / p)
