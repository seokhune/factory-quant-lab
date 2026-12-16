import json
import subprocess
import sys
from pathlib import Path

import importlib.util

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / ".factory" / "hooks" / "guard.py"
spec = importlib.util.spec_from_file_location("guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def _run(event, cwd):
    return subprocess.run([sys.executable, str(GUARD)], input=json.dumps(event), capture_output=True,
                          text=True, cwd=cwd)


def test_noop_outside_repo(tmp_path):
    ev = {"tool_name": "Edit", "cwd": str(tmp_path), "tool_input": {"file_path": str(tmp_path / "sealed" / "x.json")}}
    r = _run(ev, tmp_path)
    assert r.returncode == 0 and r.stdout.strip() == ""
    ev = {"tool_name": "Execute", "cwd": str(tmp_path), "tool_input": {"command": "rm -rf sealed ledger"}}
    r = _run(ev, tmp_path)
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_blocks_edit_inside_repo():
    for sub in ("sealed/h/insample.json", "ledger/ledger.jsonl", "results/h/insample/result.json"):
        ev = {"tool_name": "Edit", "cwd": str(REPO), "tool_input": {"file_path": str(REPO / sub)}}
        r = _run(ev, REPO)
        out = json.loads(r.stdout)
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_allows_normal_edits_and_qlab_commands():
    ev = {"tool_name": "Create", "cwd": str(REPO), "tool_input": {"file_path": str(REPO / "hypotheses" / "x.yaml")}}
    assert _run(ev, REPO).stdout.strip() == ""
    ev = {"tool_name": "Execute", "cwd": str(REPO), "tool_input": {"command": "python -m qlab seal x"}}
    assert _run(ev, REPO).stdout.strip() == ""
    ev = {"tool_name": "Execute", "cwd": str(REPO), "tool_input": {"command": "cat ledger/ledger.jsonl"}}
    assert _run(ev, REPO).stdout.strip() == ""


def test_blocks_shell_and_patch_mutation():
    assert guard.decide({"tool_name": "Execute", "cwd": str(REPO),
                         "tool_input": {"command": "echo {} > ledger/ledger.jsonl"}}, str(REPO))
    assert guard.decide({"tool_name": "Execute", "cwd": str(REPO),
                         "tool_input": {"command": "Remove-Item -Recurse results\\h"}}, str(REPO))
    patch = "*** Begin Patch\n*** Update File: sealed/h/insample.json\n@@\n-a\n+b\n*** End Patch"
    assert guard.decide({"tool_name": "ApplyPatch", "cwd": str(REPO), "tool_input": {"patch": patch}}, str(REPO))


def test_windows_paths():
    root = r"C:\Users\Someone\My Labs\factory-quant-lab"
    ev = {"tool_name": "Edit", "cwd": root, "tool_input": {"file_path": r"c:/users/someone/my labs/factory-quant-lab/SEALED/h/insample.json"}}
    assert guard.decide(ev, root)
    ev = {"tool_name": "Edit", "cwd": root, "tool_input": {"file_path": r"sealed\h\insample.json"}}
    assert guard.decide(ev, root)
    ev = {"tool_name": "Edit", "cwd": root, "tool_input": {"file_path": r"C:\Users\Someone\My Labs\other\sealed\x.json"}}
    assert guard.decide(ev, root) is None
    ev = {"tool_name": "Edit", "cwd": root, "tool_input": {"file_path": r"C:\Users\Someone\My Labs\factory-quant-lab-old\sealed\x.json"}}
    assert guard.decide(ev, root) is None  # prefix trick does not match
    ev = {"tool_name": "Execute", "cwd": r"D:\elsewhere", "tool_input": {"command": "del sealed\\x.json"}}
    assert guard.decide(ev, root) is None
    ev = {"tool_name": "Execute", "cwd": root, "tool_input": {"command": "py -3 -m qlab backtest h"}}
    assert guard.decide(ev, root) is None


def test_malformed_input_is_noop():
    r = subprocess.run([sys.executable, str(GUARD)], input="not json", capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout == ""


def test_hooks_json_is_cross_platform():
    cfg = json.loads((REPO / ".factory" / "hooks.json").read_text())
    cmd = cfg["PreToolUse"][0]["hooks"][0]["command"]
    assert "$" not in cmd and "%" not in cmd  # works in both /bin/sh and cmd.exe
    assert "python" in cmd and "py -3" in cmd


def test_paper_ledger_is_protected_like_lab_state():
    root = str(REPO)
    ev = {"tool_name": "Edit", "cwd": root, "tool_input": {"file_path": str(REPO / "paper" / "ledger.jsonl")}}
    assert guard.decide(ev, root)
    ev = {"tool_name": "Execute", "cwd": root, "tool_input": {"command": "rm paper/ledger.jsonl"}}
    assert guard.decide(ev, root)
    ev = {"tool_name": "Execute", "cwd": root, "tool_input": {"command": "python -m qlab paper step"}}
    assert guard.decide(ev, root) is None
