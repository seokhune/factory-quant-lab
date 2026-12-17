#!/usr/bin/env python3
"""PreToolUse guard: block direct edits to sealed/, ledger/, results/, paper/, autopilot/ and
hypotheses/queue/ (lab state; the autopilot's failure memory, policy and stop marker are append-only
or human-only and change only through `python -m qlab` commands).

* stdlib only; works with python, python3 or py on Windows, macOS and Linux
* the repo root is derived from this file's location, never from settings
* no-op (exit 0, no output) when the session or the target is outside the repo
* returns a JSON "deny" decision on stdout (exit 0), as documented by Factory

Only `python -m qlab ...` may write those folders (queue items: `qlab queue add`; failure memory,
red-team notes, stops: `qlab autopilot ...`; the policy is edited and sealed by a human). This hook is a convenience;
`python -m qlab verify` detects tampering even when the hook is not active.
"""
from __future__ import annotations

import json
import ntpath
import os
import posixpath
import re
import sys

PROTECTED = ("sealed", "ledger", "results", "paper", "autopilot")
PROTECTED_NESTED = ("hypotheses/queue",)  # sub-folders of otherwise editable folders
EDIT_TOOLS = {"Create", "Edit", "ApplyPatch", "Write", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Execute", "Bash"}
MUTATING = re.compile(
    r"(^|[\s;&|(])(rm|rmdir|mv|cp|del|erase|move|copy|ren|rename|truncate|tee|touch|chmod|attrib|"
    r"sed\s+-i|perl\s+-i|Remove-Item|Set-Content|Add-Content|Out-File|Move-Item|Copy-Item|"
    r"Clear-Content|New-Item|git\s+(checkout|restore|rm|reset|clean))\b|>>?|\bopen\([^)]*['\"][wa]",
    re.IGNORECASE,
)
QLAB_CMD = re.compile(
    r"^\s*(((\.[\\/])?\.venv[\\/](bin|Scripts)[\\/])?(python3?|py(\s+-3(\.\d+)?)?)(\.exe)?\s+-m\s+qlab\b"
    r"|(sh\s+)?(\.[\\/])?scripts[\\/]qlab(\.cmd)?(\s|$))",
    re.IGNORECASE,
)
CHAINED = re.compile(r"&&|\|\||[;&|`>]|\$\(")  # a second command or a redirect after a qlab call
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _is_windows_path(p: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", p)) or p.startswith("\\\\") or ("\\" in p and "/" not in p)


def _norm(p: str, windows: bool) -> str:
    if windows:
        return ntpath.normcase(ntpath.normpath(p.replace("/", "\\")))
    return posixpath.normpath(p)


def resolve(path: str, cwd: str) -> str:
    windows = _is_windows_path(path) or _is_windows_path(cwd)
    mod = ntpath if windows else posixpath
    p = path if mod.isabs(path) else mod.join(cwd or "", path)
    return _norm(p, windows)


def inside(path: str, root: str) -> bool:
    windows = _is_windows_path(path) or _is_windows_path(root)
    a, r = _norm(path, windows), _norm(root, windows)
    sep = "\\" if windows else "/"
    return a == r or a.startswith(r.rstrip(sep) + sep)


def protected_part(path: str, root: str):
    """Return the protected top-level folder a path falls in, or None."""
    if not inside(path, root):
        return None
    windows = _is_windows_path(path) or _is_windows_path(root)
    rel = _norm(path, windows)[len(_norm(root, windows)):].lstrip("\\/")
    first = re.split(r"[\\/]", rel)[0] if rel else ""
    if first.lower() in PROTECTED:
        return first
    rel_l = rel.replace("\\", "/").lower()
    for nested in PROTECTED_NESTED:
        if rel_l == nested or rel_l.startswith(nested + "/"):
            return nested
    return None


def _patch_paths(patch: str):
    for line in patch.splitlines():
        m = re.match(r"^\*\*\* (?:Add|Update|Delete) File:\s*(.+)$", line) or \
            re.match(r"^(?:\+\+\+|---) (?:[ab]/)?(.+)$", line) or \
            re.match(r"^\*\*\* Move to:\s*(.+)$", line)
        if m and m.group(1).strip() != "/dev/null":
            yield m.group(1).strip()


def decide(event: dict, root: str = REPO_ROOT):
    """Return a deny reason (str) or None. Pure function for tests."""
    tool = event.get("tool_name") or ""
    ti = event.get("tool_input") or {}
    cwd = event.get("cwd") or os.getcwd()
    if tool in EDIT_TOOLS:
        paths = [ti.get(k) for k in ("file_path", "path", "notebook_path") if isinstance(ti.get(k), str)]
        for key in ("patch", "input", "diff"):
            if isinstance(ti.get(key), str):
                paths += list(_patch_paths(ti[key]))
        for p in paths:
            part = protected_part(resolve(p, cwd), root)
            if part:
                return (f"'{part}/' is append-only lab state. Edits are blocked; use `python -m qlab` "
                        f"commands (seal/backtest). To change a hypothesis, create a new id.")
        return None
    if tool in SHELL_TOOLS:
        cmd = ti.get("command") or ""
        if not isinstance(cmd, str):
            return None
        if QLAB_CMD.match(cmd) and not CHAINED.search(re.sub(r"\d?>&\d", "", cmd)):
            return None  # a plain qlab command (only qlab itself may write lab state)
        if not inside(resolve(cwd, cwd), root) and _norm(root, _is_windows_path(root)) not in \
                _norm(cmd, _is_windows_path(root)):
            return None  # session outside this repo: not our business
        mentions = re.search(r"(^|[\s\"'=/\\])(sealed|ledger|results|paper|autopilot|hypotheses[\\/]+queue)"
                             r"([\\/]|\s|$|[\"'])", cmd, re.IGNORECASE)
        if mentions and MUTATING.search(cmd):
            return ("Shell commands that modify sealed/, ledger/, results/, paper/, autopilot/ or hypotheses/queue/ "
                    "are blocked. Use `python -m qlab` commands instead.")
    return None


def main() -> int:
    try:
        raw = sys.stdin.read()
        event = json.loads(raw) if raw.strip() else {}
    except Exception:
        return 0  # never break the session on malformed input
    cwd = event.get("cwd") or os.getcwd()
    paths_in_repo = inside(resolve(cwd, cwd), REPO_ROOT)
    ti = event.get("tool_input") or {}
    target = ti.get("file_path") or ti.get("path") or ""
    if not paths_in_repo and not (isinstance(target, str) and target and inside(resolve(target, cwd), REPO_ROOT)) \
            and event.get("tool_name") not in ("ApplyPatch", "Execute", "Bash"):
        return 0
    reason = decide(event)
    if reason:
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": reason}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
