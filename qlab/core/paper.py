"""Paper-trading integrity primitives: eligibility, seal lock, paper ledger, verification.

Paper trading here is a *simulation*: no broker, no keys, no orders ever leave this process.
Plain library (not a plugin) so that the rules below cannot be configured away:

* Only a hypothesis that is sealed, has a recorded in-sample run and a corrected verdict of
  PASS can start as ``validated``. A sealed + run hypothesis with FAIL may start only with an
  explicit ``exploratory`` label (shown separately). Unsealed, never-run, ERROR or tampered
  hypotheses are refused.
* The session is locked to the in-sample seal hash. Strategy, params, universe, portfolio and
  cost models are read from the sealed spec on every step and the seal is re-verified; there
  is no way to pass different parameters.
* Every start / step / stop is an entry in ``paper/ledger.jsonl``: append-only and
  hash-chained like the research ledger. ``verify`` checks the chain and that every session
  points at an intact seal, that bars only move forward and that nothing follows a stop.
* ``live`` sessions are forward-only: the first scored bar is the one after the latest complete
  bar at start time. ``replay`` sessions (simulated over stored data) are allowed only inside a
  holdout window that was already opened under a holdout seal and run, and are labelled replay.
* A step is idempotent per bar: a bar already in the ledger for that session is skipped.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd

from . import integrity
from .lab import Lab
from .types import ERROR, PASS

LABELS = ("validated", "exploratory")
MODES = ("live", "replay")


class PaperError(integrity.IntegrityError):
    pass


def paper_ledger(lab: Lab) -> integrity.Ledger:
    return integrity.Ledger(lab.root / "paper" / "ledger.jsonl")


def sessions(lab: Lab) -> Dict[str, Dict[str, Any]]:
    """session_id -> {start, steps[], stop} from the paper ledger (read-only view)."""
    out: Dict[str, Dict[str, Any]] = {}
    for e in paper_ledger(lab).entries():
        p = e["payload"]
        sid = p.get("session")
        if e["event"] == "paper_start":
            out[sid] = {"id": sid, "hypothesis_id": e["hypothesis_id"], "start": e, "steps": [], "stop": None}
        elif sid in out:
            if e["event"] == "paper_step":
                out[sid]["steps"].append(e)
            elif e["event"] == "paper_stop":
                out[sid]["stop"] = e
    return out


def active_session(lab: Lab, hid: str) -> Optional[Dict[str, Any]]:
    act = [s for s in sessions(lab).values() if s["hypothesis_id"] == hid and s["stop"] is None]
    return act[-1] if act else None


def eligibility(lab: Lab, hid: str, exploratory: bool = False) -> Dict[str, Any]:
    """Decide (in Python) whether a hypothesis may start paper trading, and with which label."""
    from . import summary
    ledger = integrity.Ledger(lab.ledger_path)
    if not ledger.find("seal", hid, "insample"):
        raise PaperError(f"'{hid}' is not sealed - only sealed hypotheses can be paper traded")
    spec, seal_hash, _ = integrity.load_sealed(lab, hid, "insample")
    if not ledger.find("run", hid, "insample"):
        raise PaperError(f"'{hid}' has no recorded in-sample run - backtest it first")
    s = summary.lab_summary(lab)
    if not s["check"]["ok"]:
        raise PaperError("lab integrity check failed - fix (report) tampering before paper trading")
    row = next((h for h in s["hypotheses"] if h["id"] == hid), None)
    corrected = (row or {}).get("corrected")
    raw = ((row or {}).get("insample") or {}).get("raw")
    if corrected == PASS:
        label = "validated"
    elif raw == ERROR or corrected == ERROR:
        raise PaperError(f"'{hid}' has verdict ERROR - it cannot be paper traded, not even exploratory")
    elif exploratory:
        label = "exploratory"
    else:
        raise PaperError(f"'{hid}' corrected verdict is {corrected}, not PASS. Paper trading is only for "
                         f"validated hypotheses; pass --exploratory to run it labelled exploratory.")
    return {"label": label, "seal_hash": seal_hash, "corrected": corrected, "raw": raw, "spec": spec,
            "insample_metrics": ((row or {}).get("insample") or {}).get("result", {}).get("metrics", {})}


def replay_allowed(lab: Lab, hid: str, start: pd.Timestamp) -> None:
    """Replay over stored data only inside an already opened (sealed + run) holdout window."""
    hs = lab.settings.get("holdout_start")
    he = lab.settings.get("holdout_end")
    ledger = integrity.Ledger(lab.ledger_path)
    if he and start > pd.Timestamp(he, tz="UTC"):
        return
    if hs and start < pd.Timestamp(hs, tz="UTC"):
        raise PaperError("replay start lies before the holdout boundary (in-sample data); replay is "
                         "only for data after the in-sample period")
    if not (ledger.find("seal", hid, "holdout") and ledger.find("run", hid, "holdout")):
        raise PaperError("replay over stored data inside the holdout window needs the holdout phase "
                         "sealed and run first (python -m qlab seal <id> --phase holdout; backtest --phase holdout)")
    integrity.load_sealed(lab, hid, "holdout")


def check_seal_lock(lab: Lab, session: Dict[str, Any]) -> dict:
    """Re-verify the sealed spec and that it is the one the session was started with."""
    hid = session["hypothesis_id"]
    spec, seal_hash, _ = integrity.load_sealed(lab, hid, "insample")
    if seal_hash != session["start"]["payload"]["seal_hash"]:
        raise PaperError(f"seal lock broken for '{hid}': session was started on "
                         f"{session['start']['payload']['seal_hash'][:12]}..., seal is now {seal_hash[:12]}...")
    return spec


def verify_paper(lab: Lab) -> List[str]:
    """Tamper check of the paper ledger (used by ``python -m qlab verify``)."""
    led = paper_ledger(lab)
    probs = [f"paper ledger: {p}" for p in led.verify()]
    if probs:
        return probs
    research = integrity.Ledger(lab.ledger_path)
    seen_sessions = set()
    last_bar: Dict[str, str] = {}
    stopped = set()
    for e in led.entries():
        p = e["payload"]
        sid = p.get("session")
        if e["event"] == "paper_start":
            if sid in seen_sessions:
                probs.append(f"paper session {sid} started twice")
            seen_sessions.add(sid)
            seals = research.find("seal", e["hypothesis_id"], "insample")
            if not seals or seals[0]["payload"]["seal_hash"] != p.get("seal_hash"):
                probs.append(f"paper session {sid}: seal hash does not match the research ledger")
            else:
                try:
                    integrity.load_sealed(lab, e["hypothesis_id"], "insample")
                except integrity.IntegrityError as exc:
                    probs.append(f"paper session {sid}: {exc}")
            if p.get("label") not in LABELS or p.get("mode") not in MODES:
                probs.append(f"paper session {sid}: bad label/mode")
        elif e["event"] in ("paper_step", "paper_stop"):
            if sid not in seen_sessions:
                probs.append(f"paper {e['event']} for unknown session {sid}")
                continue
            if sid in stopped:
                probs.append(f"paper session {sid}: entry after stop")
            if e["event"] == "paper_stop":
                stopped.add(sid)
                continue
            bar = p.get("bar")
            if sid in last_bar and pd.Timestamp(bar) <= pd.Timestamp(last_bar[sid]):
                probs.append(f"paper session {sid}: bar {bar} is not after {last_bar[sid]} (duplicate or backwards)")
            last_bar[sid] = bar
    return probs
