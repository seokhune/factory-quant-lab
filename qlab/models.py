"""Model routing for the project droids (token / cost optimisation).

`lab.yaml` -> `models:` names model *tiers* (cheap, mid, strong) and *profiles* that map each droid
to a tier. `python -m qlab models apply --profile <name>` rewrites only the `model:` and
`reasoningEffort:` lines in the YAML frontmatter of `.factory/droids/*.md`; everything else in the
file is left byte for byte. Same profile in -> same files out (deterministic, idempotent).

Field semantics follow the Factory docs (custom droids):
  https://docs.factory.com/harness/subagents  (`model`: `inherit` or a public model ID or an exact
  BYOK `custom:` ID; `reasoningEffort`: low | medium | high, ignored when `model` is `inherit`).
Model IDs and credit multipliers: https://docs.factory.com/models
Nothing here calls a model or a network; it only edits text files.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

# Defaults used when lab.yaml has no `models:` section. IDs are from https://docs.factory.com/models
# (snapshot 2026-12). Catalogs change: if a pinned ID is retired or blocked by your org policy,
# a droid pinned to it fails to start (it does not fall back to the parent model), so switch the
# tier to another listed ID or use the `inherit` profile.
DEFAULT_MODELS = {
    "profile": "budget",
    "tiers": {
        "cheap": {"model": "claude-haiku-5-5", "reasoningEffort": "low"},      # 0.04x
        "mid": {"model": "claude-sonnet-5-5", "reasoningEffort": "medium"},    # 0.8x
        "strong": {"model": "claude-opus-5-5", "reasoningEffort": "high"},     # 1.6x
        # other-vendor tiers for the red-team droid (it must not share the researcher's vendor)
        "cheap_alt": {"model": "gpt-6-luna", "reasoningEffort": "low"},        # 0.04x
        "mid_alt": {"model": "gpt-6.2-sol", "reasoningEffort": "medium"},      # 0.8x
    },
    "profiles": {
        "budget": {"registrar": "cheap", "backtester": "cheap", "trader": "cheap", "lab-status": "cheap",
                   "auditor": "cheap", "researcher": "cheap", "redteam": "cheap_alt"},
        "balanced": {"registrar": "cheap", "backtester": "cheap", "trader": "cheap", "lab-status": "cheap",
                     "auditor": "mid", "researcher": "mid", "redteam": "mid_alt"},
        "quality": {"registrar": "cheap", "backtester": "cheap", "trader": "cheap", "lab-status": "cheap",
                    "auditor": "mid", "researcher": "strong", "redteam": "mid_alt"},
        "inherit": {"registrar": "inherit", "backtester": "inherit", "trader": "inherit",
                    "lab-status": "inherit", "auditor": "inherit", "researcher": "inherit", "redteam": "inherit"},
    },
}

# IDs seen on https://docs.factory.com/models when this kit was written, with their multiplier.
# Used only to warn ("not in the snapshot"), never to block: the live catalog is authoritative.
DOCUMENTED_SNAPSHOT = {
    "claude-haiku-5-5": 0.04, "gpt-6-luna": 0.04, "glm-5.3-flash": 0.06, "minimax-m3.1-flash": 0.06,
    "gpt-6-luna-fast": 0.08, "claude-sonnet-5-5": 0.8, "gpt-6.2-sol": 0.8, "claude-opus-5-5": 1.6,
}

EFFORTS = ("low", "medium", "high")  # values documented for droid frontmatter
_ID = re.compile(r"^(custom:\S+|[a-z0-9][a-z0-9._-]*)$")


class ModelsError(ValueError):
    pass


def settings(raw_config: dict) -> dict:
    """Merge lab.yaml `models:` over the defaults (tiers/profiles merged by key)."""
    user = (raw_config or {}).get("models") or {}
    out = {"profile": user.get("profile", DEFAULT_MODELS["profile"]),
           "tiers": {**DEFAULT_MODELS["tiers"], **(user.get("tiers") or {})},
           "profiles": {**DEFAULT_MODELS["profiles"], **(user.get("profiles") or {})}}
    return out


def _check_target(droid: str, t: dict) -> dict:
    model = str(t.get("model", "")).strip()
    if model != "inherit" and not _ID.match(model):
        raise ModelsError(f"{droid}: model {model!r} is not 'inherit', a model ID or a 'custom:' ID")
    effort = t.get("reasoningEffort")
    if model == "inherit":
        effort = None  # documented as ignored with inherit; keep the file clean
    elif effort is not None and str(effort) not in EFFORTS:
        raise ModelsError(f"{droid}: reasoningEffort {effort!r} must be one of {', '.join(EFFORTS)}")
    return {"model": model, "reasoningEffort": None if effort is None else str(effort)}


def resolve(cfg: dict, profile: Optional[str] = None) -> Dict[str, dict]:
    """droid name -> {"model", "reasoningEffort"} for a profile."""
    name = profile or cfg["profile"]
    if name not in cfg["profiles"]:
        raise ModelsError(f"unknown models profile {name!r}; known: {', '.join(sorted(cfg['profiles']))}")
    out = {}
    for droid, choice in sorted((cfg["profiles"][name] or {}).items()):
        if isinstance(choice, dict):
            target = choice
        elif choice == "inherit":
            target = {"model": "inherit"}
        elif choice in cfg["tiers"]:
            target = cfg["tiers"][choice]
        else:
            raise ModelsError(f"profile {name}: droid {droid} -> unknown tier {choice!r}")
        out[droid] = _check_target(droid, target)
    return out


def _split(text: str):
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    if not lines or lines[0].strip() != "---":
        raise ModelsError("no YAML frontmatter")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ModelsError("unterminated YAML frontmatter")
    return nl, lines, end


def read_frontmatter_models(text: str) -> dict:
    _, lines, end = _split(text)
    out = {"name": None, "model": None, "reasoningEffort": None}
    for ln in lines[1:end]:
        m = re.match(r"^(name|model|reasoningEffort):\s*(.*?)\s*$", ln)
        if m:
            out[m.group(1)] = m.group(2).strip("\"'") or None
    return out


def rewrite(text: str, target: dict) -> str:
    """Set `model:` (and `reasoningEffort:` right after it, or drop it) in the frontmatter."""
    nl, lines, end = _split(text)
    head = [ln for ln in lines[1:end] if not re.match(r"^(model|reasoningEffort):", ln)]
    new = [f"model: {target['model']}"]
    if target.get("reasoningEffort"):
        new.append(f"reasoningEffort: {target['reasoningEffort']}")
    # keep the conventional spot: after name/description, before tools
    idx = next((i for i, ln in enumerate(head) if re.match(r"^(tools|mcpServers):", ln)), len(head))
    head[idx:idx] = new
    return nl.join([lines[0], *head, *lines[end:]])


def apply(droids_dir: Path, plan: Dict[str, dict], write: bool = True) -> List[dict]:
    """Rewrite each droid file named in the plan. Returns one row per droid (changed or not)."""
    rows = []
    for droid, target in sorted(plan.items()):
        path = droids_dir / f"{droid}.md"
        if not path.is_file():
            rows.append({"droid": droid, "status": "missing", "path": str(path), **target})
            continue
        old = path.read_text(encoding="utf-8")
        new = rewrite(old, target)
        changed = new != old
        if changed and write:
            path.write_bytes(new.encode("utf-8"))
        rows.append({"droid": droid, "status": "changed" if changed else "ok", "path": str(path),
                     "before": read_frontmatter_models(old), **target})
    return rows


def warnings(plan: Dict[str, dict]) -> List[str]:
    out = []
    for droid, t in sorted(plan.items()):
        m = t["model"]
        if m != "inherit" and not m.startswith("custom:") and m not in DOCUMENTED_SNAPSHOT:
            out.append(f"{droid}: {m} is not in this kit's snapshot of docs.factory.com/models; "
                       "check it exists in /model before relying on it")
    return out
