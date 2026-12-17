"""Integrity primitives that no configuration can switch off.

Seals (SHA-256 over canonical JSON), the hash-chained append-only ledger,
one-shot run tokens, the holdout data guard, the causality (lookahead) probe
and whole-lab verification live here. Gate plugins *use* these functions; the
CLI also calls ``post_run_verify`` / ``verify_lab`` directly after every
pipeline step, so replacing or removing a plugin cannot skip them.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yaml

from . import universe as uni
from .lab import REQUIRED_GATES, Lab, required_gates_for
from .types import ERROR, FAIL, PASS, Bars, GateResult

GENESIS = "0" * 64
PHASES = ("insample", "holdout")


class IntegrityError(RuntimeError):
    pass


class SealError(IntegrityError):
    pass


class HoldoutError(IntegrityError):
    pass


class LookaheadError(IntegrityError):
    pass


class RerunError(IntegrityError):
    pass


# --------------------------------------------------------------------------
# hashing
# --------------------------------------------------------------------------
def _jsonable(obj: Any) -> Any:
    return json.loads(json.dumps(obj, default=str))


def canonical_json(obj: Any) -> bytes:
    return json.dumps(_jsonable(obj), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: os.PathLike) -> str:
    return sha256_hex(Path(path).read_bytes())


def clean_nan(obj: Any) -> Any:
    """Recursively turn NaN/inf into None so JSON keeps 'missing' as null (never 0)."""
    if isinstance(obj, dict):
        return {k: clean_nan(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean_nan(v) for v in obj]
    if isinstance(obj, (float, np.floating)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, np.integer):
        return int(obj)
    if obj is pd.NaT:
        return None
    return obj


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_readonly(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
    except OSError:
        pass


# --------------------------------------------------------------------------
# ledger
# --------------------------------------------------------------------------
class Ledger:
    """Append-only JSONL; each entry carries prev_hash and its own hash."""

    def __init__(self, path: os.PathLike) -> None:
        self.path = Path(path)

    def entries(self) -> List[dict]:
        if not self.path.exists():
            return []
        out = []
        for i, line in enumerate(self.path.read_text(encoding="utf-8").splitlines()):
            if not line.strip():
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise IntegrityError(f"ledger line {i + 1} is not valid JSON: {exc}") from None
        return out

    @staticmethod
    def entry_hash(entry: dict) -> str:
        body = {k: v for k, v in entry.items() if k != "hash"}
        return sha256_hex(canonical_json(body))

    def verify(self) -> List[str]:
        problems = []
        try:
            ents = self.entries()
        except IntegrityError as exc:
            return [str(exc)]
        prev = GENESIS
        for i, e in enumerate(ents):
            if e.get("seq") != i:
                problems.append(f"ledger entry {i}: seq is {e.get('seq')} (expected {i})")
            if e.get("prev_hash") != prev:
                problems.append(f"ledger entry {i}: prev_hash breaks the chain")
            if self.entry_hash(e) != e.get("hash"):
                problems.append(f"ledger entry {i}: hash mismatch (entry was edited)")
            prev = e.get("hash")
        return problems

    def head(self) -> str:
        ents = self.entries()
        return ents[-1]["hash"] if ents else GENESIS

    def append(self, event: str, hypothesis_id: Optional[str], phase: Optional[str],
               payload: dict) -> dict:
        problems = self.verify()
        if problems:
            raise IntegrityError("refusing to append to a broken ledger: " + "; ".join(problems))
        ents = self.entries()
        entry = {
            "seq": len(ents),
            "ts": _now(),
            "event": event,
            "hypothesis_id": hypothesis_id,
            "phase": phase,
            "payload": _jsonable(clean_nan(payload)),
            "prev_hash": ents[-1]["hash"] if ents else GENESIS,
        }
        entry["hash"] = self.entry_hash(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        return entry

    def find(self, event: str, hypothesis_id: Optional[str] = None,
             phase: Optional[str] = None) -> List[dict]:
        return [e for e in self.entries() if e["event"] == event
                and (hypothesis_id is None or e["hypothesis_id"] == hypothesis_id)
                and (phase is None or e["phase"] == phase)]


def attempt_count(lab: Lab) -> int:
    """Every sealed in-sample hypothesis is one attempt, whatever its outcome."""
    return len(Ledger(lab.ledger_path).find("seal", phase="insample"))


# Keys that decide a hypothesis' return stream; wording and pass criteria are left out, so
# rewording a draft is not a new variant but changing a parameter, period or cost is.
FINGERPRINT_KEYS = ("universe", "strategy", "period", "costs", "cost_models", "portfolio", "risk",
                    "validation", "forecast")


def attempt_fingerprint(spec: dict) -> str:
    return sha256_hex(canonical_json({k: spec.get(k) for k in FINGERPRINT_KEYS if k in spec}))


def attempts_ledger(lab: Lab) -> "Ledger":
    """Hash-chained append-only ``ledger/attempts.jsonl`` (drafts shown, exploratory looks).

    Kept apart from ``ledger.jsonl`` so showing a draft never touches the seal/run ledger; every
    seal records this file's length and head hash, so truncating it is detected by verify_lab."""
    return Ledger(Path(lab.ledger_path).parent / "attempts.jsonl")


def lab_attempts(lab: Lab, count_variants: Optional[bool] = None) -> Dict[str, Any]:
    """Lab-wide attempt count: sealed hypotheses plus the records of ``ledger/attempts.jsonl``.

    ``attempt`` entries (appended by the ``ledger.attempts`` plugin) record drafts that were
    created or shown and exploratory runs. Per hypothesis id the count is the number of distinct
    spec fingerprints it was shown or sealed with (``lab.attempts_count_variants``, default true;
    false = one per id), at least 1. Every exploratory record counts as one. ``unsealed`` is the
    surplus over the sealed in-sample count and is added to the Deflated Sharpe N."""
    if count_variants is None:
        count_variants = bool(lab.settings.get("attempts_count_variants", True))
    ents = Ledger(lab.ledger_path).entries()
    sealed: Dict[str, Optional[str]] = {}
    for e in ents:
        if e["event"] == "seal" and e["phase"] == "insample":
            try:
                doc = json.loads(lab.sealed_path(e["hypothesis_id"], "insample").read_text(encoding="utf-8"))
                sealed[e["hypothesis_id"]] = attempt_fingerprint(doc["spec"])
            except Exception:
                sealed[e["hypothesis_id"]] = None
    variants: Dict[str, set] = {}
    drafted, exploratory = set(), 0
    att = attempts_ledger(lab)
    att_problems = att.verify()
    if att_problems:
        raise IntegrityError("attempts ledger is broken: " + "; ".join(att_problems))
    for e in att.entries():
        if e["event"] != "attempt":
            continue
        p = e.get("payload") or {}
        if p.get("kind") == "exploratory":
            exploratory += 1
        elif p.get("fingerprint"):
            variants.setdefault(e["hypothesis_id"], set()).add(p["fingerprint"])
        else:
            drafted.add(e["hypothesis_id"])
    per_id = {}
    for hid in set(sealed) | set(variants) | drafted:
        v = set(variants.get(hid, ()))
        if sealed.get(hid):
            v.add(sealed[hid])
        per_id[hid] = max(len(v) if count_variants else 1, 1)
    total = sum(per_id.values()) + exploratory
    return {"total": total, "sealed": len(sealed), "unsealed": max(total - len(sealed), 0),
            "exploratory": exploratory, "hypotheses": len(per_id), "per_hypothesis": per_id}


# --------------------------------------------------------------------------
# hypothesis spec
# --------------------------------------------------------------------------
REQUIRED_KEYS = ("id", "title", "statement", "universe", "strategy", "period", "metrics",
                 "pass_criteria")
OPS = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b,
       "<": lambda a, b: a < b}
DERIVED_METRICS = ("dsr", "psr", "sr0", "pbo", "wf_oos_sharpe", "wf_positive_folds", "cv_mean_sharpe")


def read_draft(lab: Lab, hid: str) -> dict:
    path = lab.draft_path(hid)
    if not path.exists():
        raise SealError(f"draft not found: hypotheses/{hid}.yaml")
    return _jsonable(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def validate_spec(lab: Lab, ctx, spec: dict, hid: str) -> List[str]:
    errs = []
    for k in REQUIRED_KEYS:
        if k not in spec:
            errs.append(f"missing key: {k}")
    if errs:
        return errs
    if spec["id"] != hid:
        errs.append(f"id '{spec['id']}' does not match file name '{hid}'")
    u = spec["universe"]
    if uni.is_multi(u):
        errs.extend(uni.validate_universe(u, ctx, lab))
    else:
        for k in ("source", "symbols", "timeframe"):
            if k not in u:
                errs.append(f"universe.{k} is required")
        if ctx is not None and "source" in u and u["source"] not in ctx.registry("data"):
            errs.append(f"unknown data source '{u['source']}'")
    st = spec["strategy"]
    if ctx is not None and st.get("name") not in ctx.registry("strategy"):
        errs.append(f"unknown strategy '{st.get('name')}'")
    p = spec["period"]
    try:
        start = pd.Timestamp(p["start"])
        end = pd.Timestamp(p["end"])
        if end <= start:
            errs.append("period.end must be after period.start")
        hs = lab.settings.get("holdout_start")
        if hs and end >= pd.Timestamp(hs):
            errs.append(f"period.end must be before the lab holdout boundary (holdout is sealed separately)")
    except Exception:
        errs.append("period.start and period.end must be ISO dates")
    known = set(ctx.registry("metric")) if ctx is not None else set()
    for m in spec["metrics"]:
        if ctx is not None and m not in known:
            errs.append(f"unknown metric '{m}'")
    for c in spec["pass_criteria"]:
        if not isinstance(c, dict) or not {"metric", "op", "value"} <= set(c):
            errs.append(f"pass criterion needs metric/op/value: {c}")
            continue
        if c["op"] not in OPS:
            errs.append(f"unsupported op {c['op']}")
        if ctx is not None and c["metric"] not in known and c["metric"] not in DERIVED_METRICS:
            errs.append(f"pass criterion uses unknown metric '{c['metric']}'")
    costs = spec.get("costs") or {}
    if costs and float(costs.get("fee_bps", 0)) + float(costs.get("slippage_bps", 0)) == 0 \
            and not costs.get("allow_zero"):
        errs.append("fees and slippage are both zero; set costs.allow_zero: true to do this on purpose")
    errs.extend(_validate_portfolio(spec))
    errs.extend(_validate_validation(spec, ctx))
    return errs


PORTFOLIO_DEFAULTS = {"rebalance": "monthly", "drift_threshold": None, "execution": "next_close",
                      "max_gross": 1.0, "max_net": 1.0, "max_weight": 1.0, "vol_target": None,
                      "vol_lookback": 63, "max_leverage": 1.0, "cash_rate_annual": 0.0,
                      "capital": 1_000_000}
REBALANCE = ("daily", "weekly", "monthly", "quarterly", "never")
VALIDATION_GATES = ("walk_forward", "purged_cv", "pbo")


def _validate_portfolio(spec: dict) -> List[str]:
    p = spec.get("portfolio")
    if p is None:
        return []
    errs = []
    unknown = set(p) - set(PORTFOLIO_DEFAULTS)
    if unknown:
        errs.append(f"unknown portfolio keys: {sorted(unknown)}")
    if p.get("rebalance", "monthly") not in REBALANCE:
        errs.append(f"portfolio.rebalance must be one of {REBALANCE}")
    if p.get("execution", "next_close") not in ("next_close", "next_open"):
        errs.append("portfolio.execution must be next_close or next_open")
    for k in ("max_gross", "max_net", "max_weight", "max_leverage"):
        if k in p and not (isinstance(p[k], (int, float)) and p[k] > 0):
            errs.append(f"portfolio.{k} must be > 0")
    if p.get("vol_target") is not None and not (isinstance(p["vol_target"], (int, float)) and p["vol_target"] > 0):
        errs.append("portfolio.vol_target must be null or > 0")
    if p.get("execution") == "next_open" and uni.is_multi(spec):
        cals = {a.get("calendar", uni.DEFAULT_CALENDAR.get(a.get("asset_class"), "weekdays"))
                for a in spec["universe"]["assets"]}
        if len(cals) > 1:
            errs.append("portfolio.execution next_open needs one shared calendar: venues open at "
                        "different instants, so a close-based signal could trade an earlier open. "
                        "Use next_close for mixed calendars.")
    return errs


def _validate_validation(spec: dict, ctx) -> List[str]:
    v = spec.get("validation")
    if v is None:
        return []
    errs = []
    unknown = set(v) - set(VALIDATION_GATES) - {"param_grid"}
    if ctx is not None:  # a plugin gate registered under that name may be configured too
        unknown -= set(ctx.registry("gate"))
    if unknown:
        errs.append(f"unknown validation keys: {sorted(unknown)}")
    grid = v.get("param_grid") or {}
    if not isinstance(grid, dict) or any(not isinstance(x, list) or not x for x in grid.values()):
        errs.append("validation.param_grid must map param -> non-empty list")
    elif ctx is not None and spec.get("strategy", {}).get("name") in ctx.registry("strategy"):
        cls = ctx.lookup("strategy", spec["strategy"]["name"])
        bad = set(grid) - set(cls.defaults)
        if bad:
            errs.append(f"validation.param_grid has params the strategy does not take: {sorted(bad)}")
    if "pbo" in v and _grid_size(grid) < 2:
        errs.append("validation.pbo needs a param_grid with at least 2 configurations")
    if ctx is not None:
        gates = ctx.registry("gate")
        for g in VALIDATION_GATES:
            if g in v and g not in gates:
                errs.append(f"validation.{g} is configured but gate.{g} is not mounted in lab.yaml")
        for g in sorted(k for k in v if k != "param_grid"):  # optional seal-time check of a gate
            check = getattr(gates.get(g), "validate_spec", None)
            if callable(check):
                errs.extend(check(spec, ctx) or [])
    return errs


def _grid_size(grid: dict) -> int:
    n = 1
    for vals in (grid or {}).values():
        n *= len(vals)
    return n if grid else 0


def normalise_spec(lab: Lab, spec: dict) -> dict:
    spec = json.loads(json.dumps(spec, default=str))
    costs = dict(lab.settings["default_costs"])
    costs.update(spec.get("costs") or {})
    spec["costs"] = costs
    spec.setdefault("risk", {"max_gross": 1.0})
    if uni.is_multi(spec):
        from . import align
        u = spec["universe"]
        u["calendar_policy"] = align.policy_with_defaults(u.get("calendar_policy"))
        for a in u["assets"]:
            a.setdefault("calendar", uni.DEFAULT_CALENDAR.get(a.get("asset_class"), "weekdays"))
            a.setdefault("multiplier", 1.0)
            a.setdefault("options", {})
        p = dict(PORTFOLIO_DEFAULTS)
        p.update(spec.get("portfolio") or {})
        spec["portfolio"] = p
        defaults = lab.settings.get("default_cost_models") or {}
        cm = {}
        for ac in sorted({a["asset_class"] for a in u["assets"]}):
            m = {"fee_bps": costs.get("fee_bps", 0), "slippage_bps": costs.get("slippage_bps", 0),
                 "borrow_bps_annual": 0.0, "funding_bps_annual": 0.0}
            m.update(defaults.get(ac) or {})
            m.update((spec.get("cost_models") or {}).get(ac) or {})
            cm[ac] = m
        spec["cost_models"] = cm
    elif spec.get("portfolio") is not None:
        p = dict(PORTFOLIO_DEFAULTS)
        p.update(spec["portfolio"])
        spec["portfolio"] = p
    spec["period"] = {"start": str(pd.Timestamp(spec["period"]["start"]).date()),
                      "end": str(pd.Timestamp(spec["period"]["end"]).date())}
    return spec


def seal(lab: Lab, ctx, hid: str, phase: str = "insample") -> dict:
    """Freeze a hypothesis (or its holdout) before any result exists."""
    if phase not in PHASES:
        raise SealError(f"phase must be one of {PHASES}")
    ledger = Ledger(lab.ledger_path)
    problems = ledger.verify()
    if problems:
        raise IntegrityError("ledger is broken: " + "; ".join(problems))
    if ledger.find("seal", hid, phase):
        raise SealError(
            f"'{hid}' ({phase}) is already sealed. Sealed files are immutable: to change anything, "
            f"create a NEW hypothesis id (it counts as another attempt)."
        )
    parent = None
    if phase == "insample":
        spec = read_draft(lab, hid)
        errs = validate_spec(lab, ctx, spec, hid)
        if errs:
            raise SealError("hypothesis is not valid:\n  - " + "\n  - ".join(errs))
        spec = normalise_spec(lab, spec)
    else:
        if not ledger.find("run", hid, "insample"):
            raise SealError("holdout can only be sealed after the in-sample run is recorded")
        if not lab.settings.get("holdout_start"):
            raise SealError("lab.yaml has no lab.holdout_start; there is no holdout to open")
        base, base_hash, _ = load_sealed(lab, hid, "insample")
        spec = dict(base)
        spec["period"] = {"start": str(lab.settings["holdout_start"]),
                          "end": str(lab.settings.get("holdout_end") or "")} 
        parent = base_hash
    seal_hash = sha256_hex(canonical_json(spec))
    token = secrets.token_hex(16)
    doc = {"hypothesis_id": hid, "phase": phase, "spec": spec, "seal_hash": seal_hash,
           "parent_seal": parent, "sealed_at": _now(), "algorithm": "sha256/canonical-json"}
    path = lab.sealed_path(hid, phase)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SealError(f"{path.name} already exists without a ledger record; run `python -m qlab verify`")
    path.write_bytes(canonical_json(doc) + b"\n")
    _make_readonly(path)
    attempt_no = attempt_count(lab) + (1 if phase == "insample" else 0)
    att = attempts_ledger(lab)
    att_problems = att.verify()
    if att_problems:
        raise IntegrityError("attempts ledger is broken: " + "; ".join(att_problems))
    att_n = len(att.entries())
    entry = ledger.append("seal", hid, phase, {"seal_hash": seal_hash, "file_sha256": file_sha256(path),
                                               "run_token": token, "attempt_no": attempt_no,
                                               "parent_seal": parent, "attempts_len": att_n,
                                               "attempts_head": att.head()})
    return {"path": str(path), "seal_hash": seal_hash, "attempt_no": attempt_no,
            "ledger_hash": entry["hash"], "run_token": token}


def load_sealed(lab: Lab, hid: str, phase: str) -> Tuple[dict, str, dict]:
    path = lab.sealed_path(hid, phase)
    ledger = Ledger(lab.ledger_path)
    events = ledger.find("seal", hid, phase)
    if not events:
        raise SealError(f"'{hid}' ({phase}) has not been sealed")
    ev = events[0]
    if not path.exists():
        raise SealError(f"sealed file missing: sealed/{hid}/{phase}.json")
    if file_sha256(path) != ev["payload"]["file_sha256"]:
        raise SealError(f"sealed file sealed/{hid}/{phase}.json was modified after sealing")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if sha256_hex(canonical_json(doc["spec"])) != ev["payload"]["seal_hash"] or \
            doc.get("seal_hash") != ev["payload"]["seal_hash"]:
        raise SealError(f"seal hash mismatch for {hid} ({phase})")
    return doc["spec"], ev["payload"]["seal_hash"], ev


def check_run_allowed(lab: Lab, hid: str, phase: str) -> dict:
    """One run per seal: the seal's token must be unused and no result may exist."""
    ledger = Ledger(lab.ledger_path)
    seal_ev = ledger.find("seal", hid, phase)
    if not seal_ev:
        raise SealError(f"'{hid}' ({phase}) has not been sealed")
    token = seal_ev[0]["payload"]["run_token"]
    used = [e for e in ledger.find("run") if e["payload"].get("run_token") == token]
    if used or ledger.find("run", hid, phase):
        raise RerunError(
            f"'{hid}' ({phase}) was already run. Re-running after seeing results is not allowed; "
            f"a changed idea must be a new hypothesis id."
        )
    if (lab.result_dir(hid, phase) / "result.json").exists():
        raise RerunError(f"results/{hid}/{phase} already exists without a ledger record")
    return seal_ev[0]


# --------------------------------------------------------------------------
# data guard
# --------------------------------------------------------------------------
_TF = {"1m": "1min", "5m": "5min", "15m": "15min", "1h": "1h", "4h": "4h", "1d": "1D", "1w": "7D"}


def bar_length(timeframe: str) -> pd.Timedelta:
    return pd.Timedelta(_TF.get(timeframe, timeframe))


def load_bars_guarded(lab: Lab, ctx, spec: dict, phase: str) -> Bars:
    """The only sanctioned way to load data for a run.

    * insample / explore: never returns a bar on or after lab.holdout_start.
    * holdout: refused unless a valid holdout seal exists for this hypothesis.
    * drops the still-forming last bar (point-in-time) and never fills NaN.
    """
    u = spec["universe"]
    hs = lab.settings.get("holdout_start")
    hs_ts = pd.Timestamp(hs, tz="UTC") if hs else None
    req_end = pd.Timestamp(spec["period"]["end"], tz="UTC") if spec["period"].get("end") else None
    if phase in ("insample", "explore"):
        if hs_ts is not None and (req_end is None or req_end >= hs_ts):
            raise HoldoutError("requested dates reach into the holdout window; seal the holdout phase first")
    elif phase == "holdout":
        load_sealed(lab, spec["id"], "holdout")  # raises if no valid holdout seal
    else:
        raise HoldoutError(f"unknown phase {phase}")
    if uni.is_multi(u):
        bars = uni.build_panel(ctx, u, req_end, hs_ts if phase != "holdout" else None,
                               boundaries=[hs_ts] if hs_ts is not None else [])
        keep = np.ones(len(bars.index), dtype=bool)
        if phase != "holdout" and hs_ts is not None:
            keep &= bars.index < hs_ts
        if req_end is not None:
            keep &= bars.index <= req_end
        keep &= (bars.index + bar_length(u["timeframe"])) <= pd.Timestamp.now(tz="UTC")
        bars = bars.take(keep)
        if phase != "holdout" and hs_ts is not None and len(bars.index) and bars.index.max() >= hs_ts:
            raise HoldoutError("holdout data leaked into an in-sample load")
        return bars
    source = ctx.lookup("data", u["source"])
    end_arg = None if req_end is None else str(req_end.date())
    bars = source.load(list(u["symbols"]), u["timeframe"], None, end_arg, dict(u.get("options") or {}))
    idx = bars.index
    keep = np.ones(len(idx), dtype=bool)
    if phase != "holdout" and hs_ts is not None:
        keep &= idx < hs_ts
    if req_end is not None:
        keep &= idx <= req_end
    now = pd.Timestamp.now(tz="UTC")
    keep &= (idx + bar_length(u["timeframe"])) <= now
    bars = Bars({k: v.loc[keep] for k, v in bars.frames.items()}, bars.timeframe, bars.periods_per_year)
    if phase != "holdout" and hs_ts is not None and len(bars.index) and bars.index.max() >= hs_ts:
        raise HoldoutError("holdout data leaked into an in-sample load")
    return bars


# --------------------------------------------------------------------------
# causality probe
# --------------------------------------------------------------------------
def causality_probe(strategy, bars: Bars, n_probes: int = 6, max_gross: float = 1.0) -> pd.DataFrame:
    """Recompute weights on truncated history; any change in the past = lookahead."""
    full = strategy.target_weights(bars)
    if not isinstance(full, pd.DataFrame):
        raise LookaheadError("target_weights must return a DataFrame (index=time, columns=symbols)")
    if not full.index.equals(bars.index):
        raise LookaheadError("target_weights index must equal the bars index")
    extra = set(full.columns) - set(bars.symbols)
    if extra:
        raise LookaheadError(f"weights for unknown symbols: {sorted(extra)}")
    gross = full.abs().sum(axis=1, min_count=1)
    if (gross > max_gross + 1e-9).any():
        raise LookaheadError(f"gross exposure exceeds risk.max_gross={max_gross}")
    n = len(bars.index)
    if n < 20:
        return full
    cuts = sorted(set(np.linspace(max(10, n // 4), n - 1, n_probes).astype(int)))
    for k in cuts:
        part = strategy.target_weights(bars.upto(k))
        a = full.iloc[:k].to_numpy(dtype=float)
        b = part.reindex(columns=full.columns).to_numpy(dtype=float)
        if a.shape != b.shape:
            raise LookaheadError(f"weights changed shape when history was truncated at row {k}")
        same = (np.isclose(a, b, atol=1e-9, equal_nan=True))
        if not same.all():
            row = int(np.argwhere(~same)[0][0])
            raise LookaheadError(
                f"lookahead detected: weight at {full.index[row]} changes when future bars are removed "
                f"(probe cut at {full.index[k - 1]})"
            )
    return full


# --------------------------------------------------------------------------
# results
# --------------------------------------------------------------------------
def write_result(lab: Lab, hid: str, phase: str, result: dict, series: pd.DataFrame,
                 extra: Optional[Dict[str, pd.DataFrame]] = None) -> Tuple[Path, str]:
    d = lab.result_dir(hid, phase)
    if (d / "result.json").exists():
        raise RerunError(f"results/{hid}/{phase} already exists")
    d.mkdir(parents=True, exist_ok=True)
    series_path = d / "series.csv"
    series.to_csv(series_path, na_rep="", float_format="%.10g")
    _make_readonly(series_path)
    result = dict(result)
    result["series_sha256"] = file_sha256(series_path)
    files = {}
    for name, frame in (extra or {}).items():
        if not name.replace("_", "").isalnum():
            raise ValueError(f"bad result file name {name}")
        fp = d / f"{name}.csv"
        frame.to_csv(fp, na_rep="", float_format="%.10g")
        _make_readonly(fp)
        files[f"{name}.csv"] = file_sha256(fp)
    if files:
        result["files_sha256"] = files
    path = d / "result.json"
    path.write_text(json.dumps(clean_nan(result), indent=2, sort_keys=True, allow_nan=False) + "\n",
                    encoding="utf-8")
    _make_readonly(path)
    return path, file_sha256(path)


def record_run(lab: Lab, hid: str, phase: str, token: str, result_sha: str, result: dict,
               gates_seen: List[str]) -> dict:
    m = result.get("metrics", {})
    return Ledger(lab.ledger_path).append("run", hid, phase, {
        "run_token": token,
        "result_sha256": result_sha,
        "verdict": result.get("verdict"),
        "gates": {g["gate"]: g["status"] for g in result.get("gates", [])},
        "gates_seen": sorted(gates_seen),
        "stats": {k: m.get(k) for k in ("sr_per_period", "n_obs", "skew", "kurtosis", "psr", "dsr")},
    })


def decide_verdict(gates: List[GateResult], criteria: List[dict]) -> str:
    """ERROR > FAIL > PASS. Decided in Python, never by a model."""
    statuses = [g.status for g in gates] + [c["status"] for c in criteria]
    if ERROR in statuses:
        return ERROR
    if FAIL in statuses:
        return FAIL
    return PASS


def evaluate_criteria(criteria: List[dict], metrics: dict) -> List[dict]:
    out = []
    for c in criteria:
        v = metrics.get(c["metric"])
        if v is None or (isinstance(v, float) and math.isnan(v)):
            status, detail = ERROR, "metric is missing (null) - cannot be judged"
        else:
            ok = OPS[c["op"]](float(v), float(c["value"]))
            status, detail = (PASS if ok else FAIL), f"{v:.6g} {c['op']} {c['value']}"
        out.append({"metric": c["metric"], "op": c["op"], "value": c["value"], "actual": v,
                    "status": status, "detail": detail})
    return out


def post_run_verify(lab: Lab, ctx, hid: str, phase: str, gates_seen: List[str]) -> List[GateResult]:
    """Core re-check after a run, regardless of which plugins are mounted."""
    out = []
    try:
        spec, _, _ = load_sealed(lab, hid, phase)
        required = required_gates_for(spec)
    except IntegrityError:
        required = REQUIRED_GATES
    missing = [g for g in required if g not in gates_seen]
    if missing:
        out.append(GateResult("core.required_gates", ERROR,
                              f"required gate(s) not active: {', '.join(missing)} - run cannot PASS"))
    else:
        out.append(GateResult("core.required_gates", PASS, "all required gates ran"))
    problems = Ledger(lab.ledger_path).verify()
    out.append(GateResult("core.ledger", ERROR if problems else PASS, "; ".join(problems) or "chain intact"))
    try:
        load_sealed(lab, hid, phase)
        out.append(GateResult("core.seal", PASS, "seal intact"))
    except IntegrityError as exc:
        out.append(GateResult("core.seal", ERROR, str(exc)))
    return out


def verify_lab(lab: Lab) -> Dict[str, Any]:
    """Whole-lab tamper check: chain, seals, tokens, results. Used by CI and audit."""
    ledger = Ledger(lab.ledger_path)
    problems = ledger.verify()
    ents = [] if problems and any("not valid JSON" in p for p in problems) else ledger.entries()
    seals = [e for e in ents if e["event"] == "seal"]
    runs = [e for e in ents if e["event"] == "run"]
    sealed_keys = set()
    tokens = {}
    for e in seals:
        key = (e["hypothesis_id"], e["phase"])
        if key in sealed_keys:
            problems.append(f"{key}: sealed twice")
        sealed_keys.add(key)
        tokens[e["payload"]["run_token"]] = key
        p = lab.sealed_path(*key)
        if not p.exists():
            problems.append(f"{key}: sealed file missing")
            continue
        if file_sha256(p) != e["payload"]["file_sha256"]:
            problems.append(f"{key}: sealed file modified after sealing")
        else:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if sha256_hex(canonical_json(doc["spec"])) != e["payload"]["seal_hash"]:
                problems.append(f"{key}: seal hash mismatch")
    if lab.sealed_dir.exists():
        for p in lab.sealed_dir.glob("*/*.json"):
            if (p.parent.name, p.stem) not in sealed_keys:
                problems.append(f"sealed/{p.parent.name}/{p.name} has no ledger seal record")
    used = set()
    run_keys = set()
    for e in runs:
        key = (e["hypothesis_id"], e["phase"])
        tok = e["payload"].get("run_token")
        if tokens.get(tok) != key:
            problems.append(f"{key}: run used a token that does not belong to its seal")
        if tok in used:
            problems.append(f"{key}: run token consumed more than once")
        used.add(tok)
        if key in run_keys:
            problems.append(f"{key}: run recorded more than once (rerun)")
        run_keys.add(key)
        rp = lab.result_dir(*key) / "result.json"
        if not rp.exists():
            problems.append(f"{key}: result.json missing")
        elif file_sha256(rp) != e["payload"]["result_sha256"]:
            problems.append(f"{key}: result.json modified after the run")
        else:
            res = json.loads(rp.read_text(encoding="utf-8"))
            sp = rp.parent / "series.csv"
            if not sp.exists() or file_sha256(sp) != res.get("series_sha256"):
                problems.append(f"{key}: series.csv missing or modified")
            for fname, fsha in (res.get("files_sha256") or {}).items():
                fp = rp.parent / fname
                if not fp.exists() or file_sha256(fp) != fsha:
                    problems.append(f"{key}: {fname} missing or modified")
    if lab.results_dir.exists():
        for p in lab.results_dir.glob("*/*/result.json"):
            if (p.parent.parent.name, p.parent.name) not in run_keys:
                problems.append(f"results/{p.parent.parent.name}/{p.parent.name} has no ledger run record")
    att = attempts_ledger(lab)
    att_problems = [f"attempts ledger: {p}" for p in att.verify()]
    if not att_problems:
        att_ents = att.entries()
        for e in seals:  # each seal anchors the attempts ledger as it was at seal time
            n = e["payload"].get("attempts_len")
            if n is None:
                continue
            head = att_ents[n - 1]["hash"] if 0 < n <= len(att_ents) else GENESIS
            if n > len(att_ents) or head != e["payload"].get("attempts_head"):
                att_problems.append(f"attempts ledger: truncated or rewritten since the seal of "
                                    f"{(e['hypothesis_id'], e['phase'])}")
    problems.extend(att_problems)
    from . import paper as _paper
    paper_problems = _paper.verify_paper(lab)
    problems.extend(paper_problems)
    return {"ok": not problems, "problems": problems, "seals": len(seals), "runs": len(runs),
            "paper_entries": len(_paper.paper_ledger(lab).entries()) if not paper_problems else None,
            "attempts": len([e for e in seals if e["phase"] == "insample"]),
            "ledger_head": ents[-1]["hash"] if ents else GENESIS}
