"""Confirm-before-seal guard, headless report opening, setup scripts and the qlab wrapper (offline)."""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from qlab import cli
from qlab.core import integrity
from qlab.core.lab import Lab
from qlab.core.loader import build_context

REPO = Path(__file__).resolve().parent.parent
HID = "btc-sma-50-200"


def q(lab_dir, *argv):
    return cli.main(["--root", str(lab_dir), *argv])


def tok(lab_dir, hid=HID):
    lab = Lab(lab_dir)
    return cli.draft_token(lab, build_context(lab), hid)[1]


def ledger_len(lab_dir):
    return len(integrity.Ledger(Lab(lab_dir).ledger_path).entries())


# -- confirmation guard -----------------------------------------------------------------------

def test_seal_and_run_refuse_without_confirmation(lab_dir, capsys):
    assert q(lab_dir, "seal", HID) == 1
    assert q(lab_dir, "run", HID, "--brief") == 1
    assert q(lab_dir, "seal", HID, "--confirm", "0000000000") == 1
    err = capsys.readouterr().err
    assert "needs confirmation" in err and "does not match" in err
    assert ledger_len(lab_dir) == 0 and not Lab(lab_dir).sealed_path(HID, "insample").exists()


def test_show_writes_nothing_and_token_is_seal_hash_prefix(lab_dir, capsys):
    assert q(lab_dir, "show", HID, "--brief") == 0
    out = capsys.readouterr().out
    token = re.search(r"confirm: ([0-9a-f]{10})", out).group(1)
    assert "WAIT for an explicit yes" in out and ledger_len(lab_dir) == 0
    assert "15 bps per side" in out and "round trip in+out = 30 bps" in out
    assert q(lab_dir, "seal", HID, "--confirm", token) == 0
    doc = integrity.load_sealed(Lab(lab_dir), HID, "insample")
    assert doc[1].startswith(token)


def test_edit_after_show_invalidates_token(lab_dir):
    old = tok(lab_dir)
    path = lab_dir / "hypotheses" / f"{HID}.yaml"
    spec = yaml.safe_load(path.read_text())
    spec["costs"] = {"fee_bps": 10, "slippage_bps": 0}     # "10 bps total" read as per side
    path.write_text(yaml.safe_dump(spec))
    new = tok(lab_dir)
    assert new != old
    assert q(lab_dir, "run", HID, "--confirm", old, "--brief") == 1
    assert ledger_len(lab_dir) == 0
    assert q(lab_dir, "run", HID, "--confirm", new, "--brief") in (0, 3)


def test_costs_line_is_explicit_per_side_and_round_trip(lab_dir, capsys):
    path = lab_dir / "hypotheses" / f"{HID}.yaml"
    spec = yaml.safe_load(path.read_text())
    spec["costs"] = {"fee_bps": 10, "slippage_bps": 0}
    path.write_text(yaml.safe_dump(spec))
    q(lab_dir, "show", HID)
    out = capsys.readouterr().out
    assert "= 10 bps per side" in out and "round trip in+out = 20 bps" in out


def test_new_prints_spec_and_stops(lab_dir, capsys):
    assert q(lab_dir, "new", "fresh-idea", "--from", "examples/btc-sma-50-200.yaml") == 0
    out = capsys.readouterr().out
    assert "SPEC fresh-idea" in out and "confirm:" in out and "costs:" in out
    assert ledger_len(lab_dir) == 0 and not Lab(lab_dir).sealed_path("fresh-idea", "insample").exists()


def test_holdout_seal_and_sealed_runs_need_no_new_token(lab_dir):
    assert q(lab_dir, "seal", HID, "--confirm", tok(lab_dir)) == 0
    assert q(lab_dir, "run", HID, "--sealed-only", "--brief") in (0, 3)
    assert q(lab_dir, "seal", HID, "--phase", "holdout") == 0


# -- skills never seal on their own -----------------------------------------------------------

def _agent_files():
    return list((REPO / ".factory" / "skills").glob("*/SKILL.md")) + list((REPO / ".factory" / "droids").glob("*.md"))


def test_skills_seal_only_with_confirm_token():
    for f in _agent_files():
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"qlab (run|seal) [^`]*", text):
            cmd = m.group(0)
            if m.group(1) == "run":
                assert "--confirm" in cmd or "--sealed-only" in cmd, f"{f.name}: {cmd}"
            else:
                assert "--confirm" in cmd or "--phase holdout" in cmd, f"{f.name}: {cmd}"
        for m in re.finditer(r"`[^`]*qlab [^`]*--open[^`]*`", text):
            pytest.fail(f"{f.name} passes --open in a command: {m.group(0)}")


def test_new_hypothesis_skill_stops_before_sealing():
    text = (REPO / ".factory" / "skills" / "new-hypothesis" / "SKILL.md").read_text(encoding="utf-8")
    stop = text.index("STOP")
    assert "Do not seal" in text[stop:]
    first_run = text.index("qlab run")
    assert first_run > stop and "explicit yes" in text[stop:first_run]
    assert "per side or round trip" in text


# -- headless report ---------------------------------------------------------------------------

def test_report_open_is_headless_safe(lab_dir, capsys, monkeypatch):
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: pytest.fail("browser opened in headless mode"))
    monkeypatch.setenv("QLAB_NO_BROWSER", "1")
    assert q(lab_dir, "run", HID, "--confirm", tok(lab_dir), "--brief", "--open") in (0, 3)
    assert q(lab_dir, "report", HID, "--open", "--brief") == 0
    out = capsys.readouterr().out
    assert out.count("headless: not opening a browser") == 2 and "reports/" in out


# -- setup scripts, wrapper, friendly missing-dependency message, hook --------------------------

def test_setup_scripts_present_and_valid():
    sh = (REPO / "scripts" / "setup.sh").read_text(encoding="utf-8")
    assert "-m venv .venv" in sh and 'pip install -q -e ".[dev]"' in sh
    if shutil.which("bash") and sys.platform != "win32":
        assert subprocess.run(["bash", "-n", str(REPO / "scripts" / "setup.sh")]).returncode == 0
    assert (REPO / "scripts" / "setup.ps1").is_file() and (REPO / "scripts" / "qlab.cmd").is_file()
    assert ".venv/bin/python" in (REPO / "scripts" / "qlab").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("sh"), reason="POSIX sh wrapper")
def test_wrapper_runs_qlab_without_venv(lab_dir):
    shutil.copytree(REPO / "scripts", lab_dir / "scripts")
    env = dict(os.environ, PYTHONPATH=str(REPO))
    r = subprocess.run(["sh", "scripts/qlab", "status", "--brief"], cwd=lab_dir, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0 and "integrity=OK" in r.stdout


def test_missing_dependency_message():
    code = ("import sys, runpy\n"
            "class Block:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'pandas': raise ModuleNotFoundError(\"No module named 'pandas'\", name='pandas')\n"
            "sys.meta_path.insert(0, Block())\n"
            "sys.argv = ['qlab', 'status']\n"
            "runpy.run_module('qlab', run_name='__main__')\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True)
    assert r.returncode != 0 and "scripts/setup.sh" in r.stderr and "Traceback" not in r.stderr


def test_hook_allows_wrapper_but_not_chained_commands():
    spec = importlib.util.spec_from_file_location("guard", REPO / ".factory" / "hooks" / "guard.py")
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    ok = ["sh scripts/qlab run x --confirm abc --brief", r"scripts\qlab.cmd status", ".venv/bin/python -m qlab audit",
          "sh scripts/qlab run x --brief 2>&1"]
    bad = ["python -m qlab status; rm -rf sealed", "sh scripts/qlab run x && rm ledger/ledger.jsonl",
           "python -m qlab status > results/x.txt"]
    for c in ok:
        assert g.decide({"tool_name": "Execute", "cwd": str(REPO), "tool_input": {"command": c}}) is None, c
    for c in bad:
        assert g.decide({"tool_name": "Execute", "cwd": str(REPO), "tool_input": {"command": c}}), c
