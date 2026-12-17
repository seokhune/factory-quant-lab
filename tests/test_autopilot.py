"""Unattended research (autopilot plugin): queue, budget, auto-seal policy, failure memory,
red-team HOLD, safety stops, hook paths and plugin CLI commands. All offline."""
import importlib.util
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from qlab import cli
from qlab.core import integrity
from qlab.core.lab import Lab
from qlab.core.loader import build_context
from qlab.plugins import _autopilot_state as aps

REPO = Path(__file__).resolve().parent.parent
UNI = {"source": "csv", "symbols": ["BTCUSDT"], "timeframe": "1d",
       "options": {"path": "data/sample/{symbol}_{timeframe}.csv"}}
BASE = {"universes": {"btc-daily": UNI}, "period": {"start": "2018-01-01", "end": "2023-12-31"},
        "costs": {"fee_bps": 10, "slippage_bps": 5}, "metrics": ["sharpe", "max_drawdown", "n_trades", "cagr"],
        "strategies": ["sma_cross", "buy_and_hold"], "max_params": 2}


def policy_doc():
    return {"version": 1, "templates": {
        "tb": dict(BASE, family="textbook", pass_criteria=[{"metric": "sharpe", "op": ">=", "value": 0.5}]),
        "strict": dict(BASE, family="textbook", strategies=["sma_cross"],
                       pass_criteria=[{"metric": "sharpe", "op": ">=", "value": 50}]),
        "err": dict(BASE, family="textbook", strategies=["sma_cross"],     # pbo is never computed here -> ERROR
                    pass_criteria=[{"metric": "pbo", "op": "<=", "value": 0.5}]),
    }}


def q(lab_dir, *argv):
    return cli.main(["--root", str(lab_dir), *argv])


def state(lab_dir):
    lab = Lab(lab_dir)
    return build_context(lab).get("autopilot")


def set_cfg(lab_dir, **kw):
    p = lab_dir / "lab.yaml"
    cfg = yaml.safe_load(p.read_text())
    cfg["config"]["autopilot"].update(kw)
    p.write_text(yaml.safe_dump(cfg, sort_keys=False))


@pytest.fixture
def ap_lab(lab_dir, monkeypatch):
    shutil.copytree(REPO / ".factory" / "droids", lab_dir / ".factory" / "droids")
    (lab_dir / "autopilot").mkdir()
    (lab_dir / "autopilot" / "policy.yaml").write_text(yaml.safe_dump(policy_doc(), sort_keys=False))
    monkeypatch.setattr(aps, "human_present", lambda: False)   # default: unattended
    return lab_dir


def seal_policy(lab_dir, monkeypatch):
    monkeypatch.setattr(aps, "human_present", lambda: True)
    st = state(lab_dir)
    token = aps.sha(st.read_policy())[:10]
    out = st.seal_policy(given_token=token)
    monkeypatch.setattr(aps, "human_present", lambda: False)
    return out


def add(lab_dir, qid, template="tb", strategy="sma_cross", params="fast=20,slow=100", priority=5):
    args = ["queue", "add", qid, "--idea", f"Idea {qid}: the SMA rule earns a positive Sharpe after costs",
            "--priority", str(priority)]
    if template:
        args += ["--template", template, "--universe", "btc-daily", "--strategy", strategy]
        if params:
            args += ["--params", params]
    return q(lab_dir, *args)


def auto_cycle(lab_dir, qid):
    assert q(lab_dir, "queue", "next", "--draft", "--brief") == 0
    assert q(lab_dir, "autopilot", "seal", qid, "--brief") == 0
    return q(lab_dir, "run", qid, "--sealed-only", "--brief")


# -- plugin CLI commands --------------------------------------------------------------------

def test_plugin_commands_are_registered_and_builtins_unchanged(ap_lab, capsys):
    assert q(ap_lab, "queue", "list", "--brief") == 0
    assert "QUEUE 0 item(s)" in capsys.readouterr().out
    assert q(ap_lab, "autopilot", "status", "--brief") == 0
    out = capsys.readouterr().out
    assert "AUTOPILOT ready" in out and "policy: not sealed" in out
    with pytest.raises(SystemExit):
        q(ap_lab, "no-such-command")
    assert "queue" not in cli.BUILTIN_COMMANDS and "run" in cli.BUILTIN_COMMANDS


# -- queue --------------------------------------------------------------------------------

def test_queue_add_next_list_priority_and_validation(ap_lab, capsys):
    assert add(ap_lab, "idea-low", params="fast=20,slow=100", priority=7) == 0
    assert add(ap_lab, "idea-high", params="fast=30,slow=120", priority=2) == 0
    assert add(ap_lab, "idea-manual", template=None, priority=1) == 0          # no template: never auto-drafted
    st = state(ap_lab)
    assert st.queue_next()["id"] == "idea-high"
    assert add(ap_lab, "idea-dup", params="fast=20,slow=100") == 1             # duplicate of a queued item
    assert add(ap_lab, "idea-high", params="fast=31,slow=120") == 1            # id taken
    assert add(ap_lab, "Bad_Id") == 2
    assert add(ap_lab, "too-many", params="fast=5,slow=10,x=1") == 1          # sma_cross has no x -> invalid spec
    assert q(ap_lab, "queue", "add", "noword", "--idea", "short") == 2
    capsys.readouterr()
    assert q(ap_lab, "queue", "list", "--brief") == 0
    out = capsys.readouterr().out
    assert out.index("idea-manual") < out.index("idea-high") < out.index("idea-low")
    # drafting needs a human-sealed policy
    assert q(ap_lab, "queue", "next", "--draft", "--brief") == 1
    assert not (ap_lab / "hypotheses" / "idea-high.yaml").exists()


def test_queue_refuses_idea_already_sealed(ap_lab, monkeypatch):
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "first", params="fast=20,slow=100") == 0
    assert auto_cycle(ap_lab, "first") in (0, 3)
    assert add(ap_lab, "again", params="fast=20,slow=100") == 1               # same spec as a sealed attempt


# -- policy seal ---------------------------------------------------------------------------

def test_policy_seal_needs_a_human_and_the_token(ap_lab, monkeypatch, capsys):
    assert q(ap_lab, "autopilot", "policy", "seal") == 1                       # not interactive
    assert "interactive terminal" in capsys.readouterr().err
    monkeypatch.setattr(aps, "human_present", lambda: True)
    monkeypatch.setattr(aps, "ask", lambda prompt: "0000000000")
    assert q(ap_lab, "autopilot", "policy", "seal") == 1
    assert state(ap_lab).policy_seal_entry() is None
    st = state(ap_lab)
    monkeypatch.setattr(aps, "ask", lambda prompt: aps.sha(st.read_policy())[:10])
    assert q(ap_lab, "autopilot", "policy", "seal") == 0
    assert state(ap_lab).policy_seal_entry()["payload"]["templates"] == ["err", "strict", "tb"]
    assert q(ap_lab, "autopilot", "policy", "show", "--brief") == 0


def test_human_present_is_false_for_scheduled_runs(monkeypatch):
    monkeypatch.setenv("QLAB_AUTOPILOT", "1")
    assert aps.human_present() is False
    monkeypatch.delenv("QLAB_AUTOPILOT")
    monkeypatch.setenv("CI", "true")
    assert aps.human_present() is False


def test_invalid_policy_cannot_be_sealed(ap_lab, monkeypatch):
    doc = policy_doc()
    doc["templates"]["tb"]["costs"] = {"fee_bps": 0, "slippage_bps": 0}
    doc["templates"]["tb"]["surprise"] = 1
    (ap_lab / "autopilot" / "policy.yaml").write_text(yaml.safe_dump(doc))
    monkeypatch.setattr(aps, "human_present", lambda: True)
    with pytest.raises(aps.AutopilotError, match="unknown keys"):
        state(ap_lab).seal_policy(given_token="x")


# -- auto seal ------------------------------------------------------------------------------

def test_auto_seal_matches_template_and_records_it(ap_lab, monkeypatch, capsys):
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "auto-one") == 0
    assert auto_cycle(ap_lab, "auto-one") in (0, 3)
    st = state(ap_lab)
    assert st.auto_sealed()["auto-one"]["template"] == "tb"
    assert integrity.Ledger(Lab(ap_lab).ledger_path).find("seal", "auto-one", "insample")
    assert {i["id"]: i["status"] for i in st.queue_items()}["auto-one"] == "done"
    assert "auto-one" in {e["hypothesis_id"] for e in st.outcomes()}


@pytest.mark.parametrize("change, why", [
    (lambda s: s.update(costs={"fee_bps": 1, "slippage_bps": 0}), "differ"),
    (lambda s: s["pass_criteria"].__setitem__(0, {"metric": "sharpe", "op": ">=", "value": 0.1}), "differ"),
    (lambda s: s.update(period={"start": "2019-01-01", "end": "2023-12-31"}), "differ"),
    (lambda s: s.update(portfolio={"rebalance": "daily"}), "differ"),
    (lambda s: s["strategy"].update(name="equal_weight", params={}), "not allowed"),
])
def test_auto_seal_refuses_anything_outside_the_template(ap_lab, monkeypatch, capsys, change, why):
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "drifted") == 0
    assert q(ap_lab, "queue", "next", "--draft", "--brief") == 0
    path = ap_lab / "hypotheses" / "drifted.yaml"
    spec = yaml.safe_load(path.read_text())
    change(spec)
    path.write_text(yaml.safe_dump(spec))
    capsys.readouterr()
    assert q(ap_lab, "autopilot", "seal", "drifted", "--brief") == 1
    assert "REFUSED" in capsys.readouterr().err
    assert not integrity.Ledger(Lab(ap_lab).ledger_path).find("seal", "drifted")
    assert {i["id"]: i["status"] for i in state(ap_lab).queue_items()}["drifted"] == "refused"


def test_auto_seal_refuses_draft_not_from_queue_with_too_many_params(ap_lab, monkeypatch):
    seal_policy(ap_lab, monkeypatch)
    doc = policy_doc()
    spec = {"id": "handmade", "title": "t", "statement": "A hand made idea that is long enough to count",
            "universe": UNI, "strategy": {"name": "sma_cross", "params": {"fast": 5, "slow": 50}},
            "period": BASE["period"], "costs": BASE["costs"], "metrics": BASE["metrics"],
            "pass_criteria": doc["templates"]["tb"]["pass_criteria"]}
    (ap_lab / "hypotheses" / "handmade.yaml").write_text(yaml.safe_dump(spec))
    st = state(ap_lab)
    assert st.match(integrity.read_draft(st.lab, "handmade"), st.sealed_policy())[0] == "tb"
    policy = st.sealed_policy()
    policy["templates"]["tb"]["max_params"] = 1
    name, reasons = st.match(integrity.read_draft(st.lab, "handmade"), policy)
    assert name is None and any("max_params" in r for r in reasons)


def test_auto_seal_without_sealed_policy_is_refused(ap_lab, monkeypatch):
    assert add(ap_lab, "nopolicy") == 0
    (ap_lab / "hypotheses" / "nopolicy.yaml").write_text(
        yaml.safe_dump(dict(yaml.safe_load((ap_lab / "examples" / "btc-sma-50-200.yaml").read_text()), id="nopolicy")))
    assert q(ap_lab, "autopilot", "seal", "nopolicy") == 1
    assert not integrity.Ledger(Lab(ap_lab).ledger_path).find("seal", "nopolicy")


def test_policy_or_lab_yaml_change_is_tamper_and_stops(ap_lab, monkeypatch, capsys):
    seal_policy(ap_lab, monkeypatch)
    assert q(ap_lab, "autopilot", "preflight", "--brief") == 0
    doc = policy_doc()
    doc["templates"]["tb"]["max_params"] = 9
    (ap_lab / "autopilot" / "policy.yaml").write_text(yaml.safe_dump(doc))
    assert q(ap_lab, "autopilot", "preflight", "--brief") == 1
    assert json.loads((ap_lab / "autopilot" / "STOPPED").read_text())["kind"] == "tamper"
    assert "STOPPED" in capsys.readouterr().err


def test_lab_yaml_change_is_tamper(ap_lab, monkeypatch):
    seal_policy(ap_lab, monkeypatch)
    set_cfg(ap_lab, daily_budget=99)                         # raising the budget unattended
    with pytest.raises(aps.TamperError):
        state(ap_lab).sealed_policy()


# -- daily budget ----------------------------------------------------------------------------

def test_budget_refuses_auto_seal_and_stops_until_next_utc_day(ap_lab, monkeypatch, capsys):
    set_cfg(ap_lab, daily_budget=1)
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "b-one", params="fast=20,slow=100") == 0
    assert add(ap_lab, "b-two", params="fast=25,slow=100") == 0
    assert auto_cycle(ap_lab, "b-one") in (0, 3)
    assert q(ap_lab, "queue", "next", "--draft", "--brief") == 0
    capsys.readouterr()
    assert q(ap_lab, "autopilot", "seal", "b-two", "--brief") == 1
    assert "daily attempt budget" in capsys.readouterr().err
    assert q(ap_lab, "autopilot", "preflight", "--brief") == 1
    marker = json.loads((ap_lab / "autopilot" / "STOPPED").read_text())
    assert marker["kind"] == "budget" and marker["until"]
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1, minutes=1)
    monkeypatch.setattr(aps, "_utcnow", lambda: tomorrow)
    st = state(ap_lab)
    assert st.stopped() is None and not (ap_lab / "autopilot" / "STOPPED").exists()
    assert st.budget()["used"] == 0


def test_budget_scope_all_refuses_interactive_seals(ap_lab):
    set_cfg(ap_lab, daily_budget=1, budget_applies_to="all")
    lab = Lab(ap_lab)
    tok = cli.draft_token(lab, build_context(lab), "btc-sma-50-200")[1]
    assert q(ap_lab, "seal", "btc-sma-50-200", "--confirm", tok) == 0
    spec = yaml.safe_load((ap_lab / "hypotheses" / "btc-sma-50-200.yaml").read_text())
    spec["id"] = "second"
    (ap_lab / "hypotheses" / "second.yaml").write_text(yaml.safe_dump(spec))
    tok2 = cli.draft_token(lab, build_context(lab), "second")[1]
    assert q(ap_lab, "seal", "second", "--confirm", tok2) == 1
    assert not integrity.Ledger(lab.ledger_path).find("seal", "second")


def test_budget_config_fails_closed(ap_lab):
    set_cfg(ap_lab, daily_budget=0)
    with pytest.raises(aps.AutopilotError):
        state(ap_lab).check_budget()


# -- failure memory and red team -------------------------------------------------------------

OBJ = ["lookahead: the 100-day window is computed on closes the engine trades at the next open, check alignment",
       "cost_realism: 15 bps per side may understate 2018 spreads on smaller venues for this pair",
       "regime_dependence: most of the return may come from the 2020-2021 bull run, a single regime"]


def test_failure_memory_is_appended_after_each_run(ap_lab, monkeypatch, capsys):
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "strict-one", template="strict") == 0
    assert auto_cycle(ap_lab, "strict-one") == 0           # FAIL is a normal exit
    st = state(ap_lab)
    rej = st.rejected()
    assert [e["hypothesis_id"] for e in rej] == ["strict-one"]
    p = rej[0]["payload"]
    assert p["verdict"] == "FAIL" and any("criterion sharpe >= 50" in f for f in p["failed"])
    assert p["statement"].startswith("Idea strict-one") and "sharpe" in p["stats"]
    assert "strict-one" in (ap_lab / "autopilot" / "memory.md").read_text()
    st.sync_outcomes()
    assert len(state(ap_lab).outcomes()) == 1                  # idempotent
    capsys.readouterr()
    assert q(ap_lab, "autopilot", "memory", "--brief") == 0
    assert "strict-one [FAIL]" in capsys.readouterr().out
    assert not st.ledger.verify()                              # hash-chained


def test_redteam_needs_three_objections_and_hold_blocks_paper(ap_lab, monkeypatch, capsys):
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "rt-one", template="strict") == 0
    assert auto_cycle(ap_lab, "rt-one") == 0
    capsys.readouterr()
    # auto-sealed and no AGREE note yet -> paper start refused
    assert q(ap_lab, "paper", "start", "rt-one", "--exploratory", "--brief") == 1
    assert "no red-team AGREE" in capsys.readouterr().err
    # two objections and a vague one -> forced HOLD
    assert q(ap_lab, "autopilot", "redteam", "rt-one", "--stance", "agree", "--objection", OBJ[0],
             "--objection", OBJ[1], "--objection", "other: bad") == 0
    out = capsys.readouterr().out
    assert "HOLD" in out and "forced HOLD" in out and "stays FAIL" in out
    assert q(ap_lab, "paper", "start", "rt-one", "--exploratory", "--brief") == 1
    assert "red-team HOLD" in capsys.readouterr().err
    # a later AGREE cannot lift a HOLD
    assert q(ap_lab, "autopilot", "redteam", "rt-one", "--stance", "agree",
             *sum((["--objection", o] for o in OBJ), [])) == 0
    assert q(ap_lab, "paper", "start", "rt-one", "--exploratory", "--brief") == 1
    assert "red-team HOLD" in capsys.readouterr().err
    assert "redteam HOLD" in (ap_lab / "autopilot" / "memory.md").read_text()


def test_redteam_agree_never_upgrades_and_unblocks_only_the_hold_check(ap_lab, monkeypatch, capsys):
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "rt-two", template="strict") == 0
    assert auto_cycle(ap_lab, "rt-two") == 0
    assert q(ap_lab, "autopilot", "redteam", "rt-two", "--stance", "agree",
             *sum((["--objection", o] for o in OBJ), [])) == 0
    note = state(ap_lab).redteam_notes("rt-two")[-1]
    assert note["stance"] == "AGREE" and note["python_verdict"] == "FAIL" and len(note["objections"]) == 3
    assert "verdict" not in {k for k in note if k != "python_verdict"}
    capsys.readouterr()
    rc = q(ap_lab, "paper", "start", "rt-two", "--brief")     # FAIL is still not paper-eligible
    assert rc == 1 and "red-team" not in capsys.readouterr().err
    with pytest.raises(SystemExit):        # only agree | hold exist; there is no "pass"
        q(ap_lab, "autopilot", "redteam", "rt-two", "--stance", "pass", "--objection", OBJ[0])
    assert q(ap_lab, "autopilot", "redteam", "never-run", "--stance", "hold") == 1


def test_interactive_hypothesis_paper_unaffected_without_hold(ap_lab):
    assert state(ap_lab).paper_block("btc-sma-50-200") is None


# -- safety stops ------------------------------------------------------------------------------

def test_consecutive_errors_stop_and_only_a_human_resumes(ap_lab, monkeypatch, capsys):
    set_cfg(ap_lab, max_consecutive_errors=2)
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "err-one", template="err", params="fast=10,slow=60") == 0
    assert add(ap_lab, "err-two", template="err", params="fast=11,slow=60") == 0
    assert add(ap_lab, "after", params="fast=12,slow=60", priority=9) == 0
    assert auto_cycle(ap_lab, "err-one") == 3
    assert state(ap_lab).error_streak() == 1 and state(ap_lab).stopped() is None
    assert auto_cycle(ap_lab, "err-two") == 3
    st = state(ap_lab)
    assert st.stopped()["kind"] == "errors" and (ap_lab / "autopilot" / "STOPPED").exists()
    capsys.readouterr()
    assert q(ap_lab, "queue", "next", "--draft", "--brief") == 1
    assert q(ap_lab, "autopilot", "preflight", "--brief") == 1
    assert "STOPPED (errors)" in capsys.readouterr().err
    # deleting the marker does not resume: it is restored as tamper
    (ap_lab / "autopilot" / "STOPPED").unlink()
    assert state(ap_lab).stopped()["kind"] == "tamper"
    assert (ap_lab / "autopilot" / "STOPPED").exists()
    # resume: refused unattended, accepted from a human who types RESUME
    assert q(ap_lab, "autopilot", "resume") == 1
    monkeypatch.setattr(aps, "human_present", lambda: True)
    monkeypatch.setattr(aps, "ask", lambda prompt: "RESUME")
    assert q(ap_lab, "autopilot", "resume", "--reason", "checked") == 0
    assert state(ap_lab).stopped() is None and not (ap_lab / "autopilot" / "STOPPED").exists()


def test_verify_failure_stops(ap_lab, monkeypatch, capsys):
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "v-one") == 0
    assert auto_cycle(ap_lab, "v-one") in (0, 3)
    import os
    import stat
    res = Lab(ap_lab).result_dir("v-one", "insample") / "result.json"
    os.chmod(res, stat.S_IREAD | stat.S_IWRITE)
    res.write_text(res.read_text().replace('"verdict"', '"verdict" ', 1))
    capsys.readouterr()
    assert q(ap_lab, "autopilot", "preflight", "--brief") == 1
    assert json.loads((ap_lab / "autopilot" / "STOPPED").read_text())["kind"] == "verify"


def test_broken_autopilot_ledger_stops(ap_lab, monkeypatch):
    seal_policy(ap_lab, monkeypatch)
    p = ap_lab / "autopilot" / "ledger.jsonl"
    p.write_text(p.read_text().replace('"interactive"', '"forged"'))
    with pytest.raises(aps.AutopilotError, match="broken"):
        state(ap_lab).preflight()
    assert json.loads((ap_lab / "autopilot" / "STOPPED").read_text())["kind"] == "tamper"


def test_same_vendor_red_team_is_refused(ap_lab, monkeypatch, capsys):
    seal_policy(ap_lab, monkeypatch)
    rt = ap_lab / ".factory" / "droids" / "redteam.md"
    rt.write_text(rt.read_text().replace("model: gpt-6-luna", "model: claude-sonnet-5-5"))
    assert q(ap_lab, "autopilot", "preflight", "--brief") == 1
    assert "same vendor" in capsys.readouterr().err
    rt.write_text(rt.read_text().replace("model: claude-sonnet-5-5", "model: inherit"))
    assert q(ap_lab, "autopilot", "preflight", "--brief") == 1
    assert aps.State.vendor("gpt-6-luna") == "openai" and aps.State.vendor("glm-5.3-flash") == "glm"


def test_status_and_digest(ap_lab, monkeypatch, capsys):
    seal_policy(ap_lab, monkeypatch)
    assert add(ap_lab, "d-one", template="strict") == 0
    assert auto_cycle(ap_lab, "d-one") == 0
    capsys.readouterr()
    assert q(ap_lab, "autopilot", "status", "--brief") == 0
    out = capsys.readouterr().out
    assert "budget: 1/4" in out and "pending=d-one" in out and "openai" in out
    assert q(ap_lab, "autopilot", "digest", "--brief") == 0
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    text = (ap_lab / "autopilot" / "digests" / f"{day}.md").read_text()
    assert "d-one" in text and "FAIL" in text and "auto, template strict" in text
    assert len(capsys.readouterr().out) <= cli.BRIEF_CAP


# -- hook, droids, skill ----------------------------------------------------------------------

def _guard():
    spec = importlib.util.spec_from_file_location("guard", REPO / ".factory" / "hooks" / "guard.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    return g


def test_hook_protects_autopilot_state_and_queue():
    g = _guard()
    deny = ["autopilot/ledger.jsonl", "autopilot/policy.yaml", "autopilot/STOPPED", "autopilot/memory.md",
            "hypotheses/queue/x.yaml", "sealed/h/insample.json", "paper/ledger.jsonl"]
    for rel in deny:
        ev = {"tool_name": "Edit", "cwd": str(REPO), "tool_input": {"file_path": str(REPO / rel)}}
        assert g.decide(ev, str(REPO)), rel
    ev = {"tool_name": "Create", "cwd": str(REPO), "tool_input": {"file_path": str(REPO / "hypotheses" / "x.yaml")}}
    assert g.decide(ev, str(REPO)) is None
    for cmd in ("rm autopilot/STOPPED", "echo x >> autopilot/ledger.jsonl", "rm -rf hypotheses/queue"):
        assert g.decide({"tool_name": "Execute", "cwd": str(REPO), "tool_input": {"command": cmd}}, str(REPO)), cmd
    for cmd in ("python -m qlab queue add x --idea abc", "sh scripts/qlab autopilot seal x --brief",
                'git commit -m "autopilot: seal x"', "git checkout lab-state"):
        assert g.decide({"tool_name": "Execute", "cwd": str(REPO), "tool_input": {"command": cmd}}, str(REPO)) is None, cmd
    root = r"C:\Labs\fql"
    assert g.decide({"tool_name": "Edit", "cwd": root, "tool_input": {"file_path": r"Hypotheses\Queue\a.yaml"}}, root)


def test_redteam_droid_is_read_only_and_other_vendor():
    from qlab import models
    rt = (REPO / ".factory" / "droids" / "redteam.md").read_text(encoding="utf-8")
    res = (REPO / ".factory" / "droids" / "researcher.md").read_text(encoding="utf-8")
    assert "\ntools: read-only\n" in rt
    m_rt, m_res = models.read_frontmatter_models(rt)["model"], models.read_frontmatter_models(res)["model"]
    assert m_rt in models.DOCUMENTED_SNAPSHOT and m_res in models.DOCUMENTED_SNAPSHOT
    assert aps.State.vendor(m_rt) != aps.State.vendor(m_res)
    assert "autopilot memory --brief" in res
    for name in ("balanced", "quality"):
        plan = models.resolve(models.settings(Lab(REPO).config), name)
        assert aps.State.vendor(plan["redteam"]["model"]) != aps.State.vendor(plan["researcher"]["model"])


def test_autopilot_skill_order_and_example_policy(lab_dir, monkeypatch):
    text = (REPO / ".factory" / "skills" / "autopilot" / "SKILL.md").read_text(encoding="utf-8")
    order = ["autopilot preflight", "queue next --draft", "autopilot seal", "git push origin lab-state",
             "qlab run <id> --sealed-only", "redteam", "autopilot digest"]
    pos = [text.index(s) for s in order]
    assert pos == sorted(pos) and "--confirm" not in text
    # the shipped example policy is valid and seals for a human
    shutil.copytree(REPO / ".factory" / "droids", lab_dir / ".factory" / "droids")
    (lab_dir / "autopilot").mkdir()
    shutil.copy(REPO / "examples" / "autopilot-policy.yaml", lab_dir / "autopilot" / "policy.yaml")
    st = state(lab_dir)
    assert st.policy_problems(st.read_policy()) == []
