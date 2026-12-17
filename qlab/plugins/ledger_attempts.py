"""ledger.attempts - record every attempt in the hash-chained ledger, not only sealed ones.

Appends an ``attempt`` entry (event ``attempt``, phase null) to the hash-chained, append-only
``ledger/attempts.jsonl`` (kept apart from ``ledger.jsonl``, so showing a draft never touches the
seal/run ledger; every seal anchors its length and head hash, and ``qlab verify`` reports any
truncation or edit):

* ``kind: draft``       when a draft is created (``hypothesis.drafted``), once per id;
* ``kind: shown``       when a valid draft is shown for confirmation (``hypothesis.shown``,
                        emitted by ``qlab show`` / ``qlab new`` / ``--confirm``), once per
                        (id, spec fingerprint), so every parameter variant that was put in
                        front of the user is on record even if it is never sealed;
* ``kind: exploratory`` through ``record_exploratory(lab, label)`` for any look at data that is
                        not a sealed run (each record counts as one trial).

``integrity.lab_attempts`` turns these records into the lab-wide attempt count that the
``dsr_holm`` gate and the corrected verdicts add to the Deflated Sharpe N. Entries go through
``Ledger.append``, so the hash chain stays intact and nothing is ever rewritten.
"""
from qlab.core import integrity


def record_attempt(lab, hid, kind, spec=None, **extra):
    """Append one attempt record (deduplicated for draft/shown). Returns the entry or None."""
    ledger = integrity.attempts_ledger(lab)
    fp = integrity.attempt_fingerprint(spec) if spec is not None else None
    if kind in ("draft", "shown"):
        for e in ledger.find("attempt", hid):
            p = e.get("payload") or {}
            if kind == "draft" and p.get("kind") == "draft":
                return None
            if kind == "shown" and p.get("fingerprint") == fp:
                return None
    payload = {"kind": kind, "fingerprint": fp}
    payload.update(extra)
    return ledger.append("attempt", hid, None, payload)


def record_exploratory(lab, label, hid=None):
    """Record an exploratory look at data (counts as one more trial in the Deflated Sharpe N)."""
    return record_attempt(lab, hid, "exploratory", label=str(label))


def apply(ctx, config):
    lab = ctx.lab
    ctx.declare_event("hypothesis.shown", required=("hypothesis_id", "spec"))
    ctx.on("hypothesis.drafted", lambda hypothesis_id, path, **_: record_attempt(lab, hypothesis_id, "draft"))
    ctx.on("hypothesis.shown", lambda hypothesis_id, spec, **_: record_attempt(lab, hypothesis_id, "shown", spec))
