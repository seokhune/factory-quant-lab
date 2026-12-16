import json

import pytest

from qlab.core import integrity
from qlab.core.summary import lab_summary

from conftest import force_writable, make, new_hypothesis

HID = "btc-sma-50-200"


def test_seal_then_run_end_to_end(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    s = p.seal(HID)
    assert len(s["seal_hash"]) == 64 and s["attempt_no"] == 1
    out = p.run(HID)
    assert out["verdict"] in ("PASS", "FAIL", "ERROR")
    assert integrity.verify_lab(lab)["ok"]
    gates = {g["gate"]: g["status"] for g in out["gates"]}
    for g in ("seal", "ledger", "holdout", "dsr_holm", "core.required_gates", "core.seal", "core.ledger"):
        assert g in gates


def test_seal_tamper_rejected(lab_dir):
    lab, ctx = make(lab_dir)
    ctx.get("pipeline").seal(HID)
    path = lab.sealed_path(HID, "insample")
    force_writable(path)
    doc = json.loads(path.read_text())
    doc["spec"]["pass_criteria"][0]["value"] = -99  # move the goalposts
    path.write_text(json.dumps(doc))
    with pytest.raises(integrity.SealError):
        ctx.get("pipeline").run(HID)
    check = integrity.verify_lab(lab)
    assert not check["ok"] and any("modified" in p for p in check["problems"])


def test_reseal_same_id_rejected(lab_dir):
    lab, ctx = make(lab_dir)
    ctx.get("pipeline").seal(HID)
    with pytest.raises(integrity.SealError):
        ctx.get("pipeline").seal(HID)


def test_rerun_rejected(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal(HID)
    p.run(HID)
    with pytest.raises(integrity.RerunError):
        p.run(HID)
    # deleting results to "try again" is detected too
    ev = integrity.Ledger(lab.ledger_path).find("run", HID)
    assert len(ev) == 1


def test_ledger_chain_tamper_detected(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal(HID)
    p.run(HID)
    lines = lab.ledger_path.read_text().splitlines()
    e = json.loads(lines[1])
    e["payload"]["verdict"] = "PASS" if e["payload"]["verdict"] != "PASS" else "FAIL"
    lines[1] = json.dumps(e, sort_keys=True)
    lab.ledger_path.write_text("\n".join(lines) + "\n")
    problems = integrity.Ledger(lab.ledger_path).verify()
    assert any("hash mismatch" in x for x in problems)
    with pytest.raises(integrity.IntegrityError):
        p.seal(new_hypothesis(lab_dir, "another-one"))


def test_result_tamper_detected(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal(HID)
    p.run(HID)
    rp = lab.result_dir(HID, "insample") / "result.json"
    force_writable(rp)
    rp.write_text(rp.read_text().replace('"verdict": "FAIL"', '"verdict": "PASS"').replace('"verdict": "ERROR"', '"verdict": "PASS"') + " ")
    s = lab_summary(lab)
    assert not s["check"]["ok"]
    assert s["hypotheses"][0]["insample"]["raw"] == "ERROR"


def test_holdout_refused_without_seal(lab_dir):
    lab, ctx = make(lab_dir)
    spec = integrity.normalise_spec(lab, integrity.read_draft(lab, HID))
    spec["period"]["end"] = "2025-06-30"
    with pytest.raises(integrity.HoldoutError):
        integrity.load_bars_guarded(lab, ctx, spec, "insample")
    with pytest.raises(integrity.SealError):
        integrity.load_bars_guarded(lab, ctx, spec, "holdout")


def test_insample_never_sees_holdout_bars(lab_dir):
    lab, ctx = make(lab_dir)
    spec = integrity.normalise_spec(lab, integrity.read_draft(lab, HID))
    bars = integrity.load_bars_guarded(lab, ctx, spec, "insample")
    import pandas as pd
    assert bars.index.max() < pd.Timestamp(lab.settings["holdout_start"], tz="UTC")


def test_holdout_requires_insample_then_opens(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    p.seal(HID)
    with pytest.raises(integrity.SealError):
        p.seal(HID, "holdout")  # no in-sample run yet
    p.run(HID)
    p.seal(HID, "holdout")
    out = p.run(HID, "holdout")
    assert {g["gate"]: g["status"] for g in out["gates"]}["holdout"] == "PASS"
    assert integrity.verify_lab(lab)["ok"]


def test_draft_period_into_holdout_cannot_be_sealed(lab_dir):
    lab, ctx = make(lab_dir)
    hid = new_hypothesis(lab_dir, "peeker", period={"start": "2018-01-01", "end": "2025-01-01"})
    with pytest.raises(integrity.SealError):
        ctx.get("pipeline").seal(hid)


def test_zero_costs_need_explicit_opt_in(lab_dir):
    lab, ctx = make(lab_dir)
    hid = new_hypothesis(lab_dir, "free-lunch", costs={"fee_bps": 0, "slippage_bps": 0})
    with pytest.raises(integrity.SealError):
        ctx.get("pipeline").seal(hid)


def test_verdict_priority():
    from qlab.core.types import GateResult
    g = [GateResult("a", "PASS"), GateResult("b", "FAIL"), GateResult("c", "ERROR")]
    assert integrity.decide_verdict(g, []) == "ERROR"
    assert integrity.decide_verdict(g[:2], []) == "FAIL"
    assert integrity.decide_verdict(g[:1], [{"status": "PASS"}]) == "PASS"
    crit = integrity.evaluate_criteria([{"metric": "sharpe", "op": ">=", "value": 1}], {"sharpe": None})
    assert crit[0]["status"] == "ERROR"
