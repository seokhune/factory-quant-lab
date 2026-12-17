"""State and rules for unattended (autopilot) research. Used by the ``autopilot`` plugin.

Everything that decides whether the autopilot may act lives here, in Python:

* the hypothesis queue (``hypotheses/queue/<id>.yaml``, written only by ``qlab queue``),
* the human-sealed policy (``autopilot/policy.yaml``; its SHA-256 is recorded by an interactive
  ``qlab autopilot policy seal``) and the template match that gates ``qlab autopilot seal``,
* the daily attempt budget (in-sample seals per UTC day),
* the hash-chained ``autopilot/ledger.jsonl``: policy seals, auto seals, run outcomes (the failure
  memory), red-team notes, stops and resumes,
* safety stops (``autopilot/STOPPED``) and the red-team HOLD that blocks paper trading.

Nothing here weakens a core rule: sealing still goes through ``integrity.seal`` (one run per seal,
holdout guard, ledger), and verdicts are still decided by the pipeline. This module can only refuse.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from qlab import models as mdl
from qlab.core import integrity
from qlab.core.types import ERROR, FAIL, PASS

QUEUE_STATUSES = ("queued", "drafted", "sealed", "done", "refused")
STOP_KINDS = ("errors", "budget", "verify", "tamper")
OBJECTION_CATEGORIES = ("lookahead", "data_snooping", "cost_realism", "regime_dependence", "survivorship",
                        "sample_size", "overfitting", "liquidity", "execution", "other")
MIN_OBJECTIONS = 3
MIN_OBJECTION_CHARS = 25
TEMPLATE_KEYS = {"family", "universes", "period", "costs", "metrics", "pass_criteria", "validation",
                 "strategies", "max_params", "max_attempts"}
REQUIRED_TEMPLATE_KEYS = ("family", "universes", "period", "costs", "metrics", "pass_criteria",
                          "strategies", "max_params")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
DEFAULTS = {"daily_budget": 4, "max_consecutive_errors": 3}
VENDOR_PREFIX = {"claude": "anthropic", "gpt": "openai", "gemini": "google", "grok": "xai"}


class AutopilotError(integrity.SealError):
    """A refusal (printed as REFUSED by the CLI)."""


def _g(v) -> str:
    return "null" if v is None else (f"{v:.4g}" if isinstance(v, float) else str(v))


def _utcnow() -> datetime:  # patched in tests
    return datetime.now(timezone.utc)


def _stamp(dt: datetime = None) -> str:
    return (dt or _utcnow()).strftime("%Y-%m-%dT%H:%M:%SZ")


def human_present() -> bool:
    """Best-effort: an interactive terminal, not a scheduled/CI run. Patched in tests."""
    if os.environ.get("QLAB_AUTOPILOT") or os.environ.get("CI"):
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def ask(prompt: str) -> str:  # patched in tests
    return input(prompt)


def sha(obj: Any) -> str:
    return integrity.sha256_hex(integrity.canonical_json(obj))


class State:
    def __init__(self, lab, ctx=None, config: Optional[dict] = None) -> None:
        self.lab, self.ctx = lab, ctx
        self.config = dict(DEFAULTS, **(config or {}))
        self.dir = lab.root / "autopilot"
        self.queue_dir = lab.hypotheses_dir / "queue"
        self.ledger = integrity.Ledger(self.dir / "ledger.jsonl")
        self.stop_path = self.dir / "STOPPED"
        self.policy_path = self.dir / "policy.yaml"
        self.memory_path = self.dir / "memory.md"
        self.digest_dir = self.dir / "digests"

    # ------------------------------------------------------------------ config
    def _positive_int(self, key: str) -> int:
        v = self.config.get(key)
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            raise AutopilotError(f"autopilot config {key} must be a positive integer (lab.yaml config.autopilot)")
        return v

    @property
    def daily_budget(self) -> int:
        return self._positive_int("daily_budget")

    @property
    def max_consecutive_errors(self) -> int:
        return self._positive_int("max_consecutive_errors")

    # ------------------------------------------------------------------ budget
    def seals_on(self, day: str) -> int:
        led = integrity.Ledger(self.lab.ledger_path)
        return sum(1 for e in led.find("seal", phase="insample") if str(e.get("ts", "")).startswith(day))

    def today(self) -> str:
        return _utcnow().strftime("%Y-%m-%d")

    def budget(self) -> Dict[str, Any]:
        used = self.seals_on(self.today())
        return {"day": self.today(), "used": used, "limit": self.daily_budget,
                "left": max(0, self.daily_budget - used)}

    def check_budget(self) -> None:
        b = self.budget()
        if b["used"] >= b["limit"]:
            raise AutopilotError(f"daily attempt budget reached: {b['used']}/{b['limit']} in-sample seals on "
                                 f"{b['day']} (UTC). Try again after 00:00 UTC; the limit is config.autopilot."
                                 f"daily_budget in lab.yaml")

    # ------------------------------------------------------------------ ledger views
    def entries(self, event: str = None) -> List[dict]:
        return [e for e in self.ledger.entries() if event is None or e["event"] == event]

    def auto_sealed(self) -> Dict[str, dict]:
        return {e["hypothesis_id"]: e["payload"] for e in self.entries("auto_seal")}

    # ------------------------------------------------------------------ policy
    def read_policy(self) -> dict:
        if not self.policy_path.exists():
            raise AutopilotError("no autopilot/policy.yaml (copy examples/autopilot-policy.yaml, edit it, then "
                                 "seal it yourself in a terminal: python -m qlab autopilot policy seal)")
        doc = yaml.safe_load(self.policy_path.read_text(encoding="utf-8")) or {}
        return json.loads(json.dumps(doc, default=str))

    def lab_config_sha(self) -> str:
        raw = yaml.safe_load((self.lab.root / "lab.yaml").read_text(encoding="utf-8")) or {}
        return sha(json.loads(json.dumps(raw, default=str)))

    def policy_problems(self, policy: dict) -> List[str]:
        errs = []
        t = policy.get("templates")
        if not isinstance(t, dict) or not t:
            return ["policy needs a non-empty templates: mapping"]
        for name, tpl in t.items():
            if not isinstance(tpl, dict):
                errs.append(f"template {name}: must be a mapping")
                continue
            unknown = set(tpl) - TEMPLATE_KEYS
            if unknown:
                errs.append(f"template {name}: unknown keys {sorted(unknown)}")
            for k in REQUIRED_TEMPLATE_KEYS:
                if k not in tpl:
                    errs.append(f"template {name}: missing {k}")
            if errs:
                continue
            if not isinstance(tpl["universes"], dict) or not tpl["universes"]:
                errs.append(f"template {name}: universes must map a key to a universe")
            if not isinstance(tpl["strategies"], list) or not tpl["strategies"]:
                errs.append(f"template {name}: strategies must be a non-empty list")
            if isinstance(tpl["max_params"], bool) or not isinstance(tpl["max_params"], int) or tpl["max_params"] < 0:
                errs.append(f"template {name}: max_params must be an integer >= 0")
            if not tpl["pass_criteria"]:
                errs.append(f"template {name}: pass_criteria must not be empty")
            if errs:
                continue
            for ukey in tpl["universes"]:
                for st in tpl["strategies"]:
                    spec = self.spec_from_template(name, tpl, "policy-check", "policy check", ukey,
                                                   {"name": st, "params": {}})
                    for e in integrity.validate_spec(self.lab, self.ctx, spec, "policy-check"):
                        errs.append(f"template {name} / {ukey} / {st}: {e}")
        return errs

    def policy_seal_entry(self) -> Optional[dict]:
        ps = self.entries("policy_seal")
        return ps[-1] if ps else None

    def sealed_policy(self) -> dict:
        """The policy, only if it is the one the human sealed and lab.yaml is unchanged since."""
        ent = self.policy_seal_entry()
        if ent is None:
            raise AutopilotError("the autopilot policy has not been sealed by a human "
                                 "(python -m qlab autopilot policy seal, in a terminal)")
        policy = self.read_policy()
        if sha(policy) != ent["payload"]["policy_sha256"]:
            raise TamperError("autopilot/policy.yaml changed since the human sealed it")
        if self.lab_config_sha() != ent["payload"]["lab_config_sha256"]:
            raise TamperError("lab.yaml changed since the autopilot policy was sealed (re-seal the policy)")
        return policy

    def seal_policy(self, given_token: str = None) -> dict:
        if not human_present():
            raise AutopilotError("sealing the autopilot policy needs a human at an interactive terminal "
                                 "(refused for scheduled, CI or agent runs)")
        policy = self.read_policy()
        errs = self.policy_problems(policy)
        if errs:
            raise AutopilotError("policy is not valid:\n  - " + "\n  - ".join(errs))
        ps = sha(policy)
        typed = given_token if given_token is not None else ask(
            f"Type the policy token {ps[:10]} to seal it (sealing lets the autopilot seal matching "
            f"hypotheses without asking you): ")
        if str(typed).strip().lower() != ps[:10]:
            raise AutopilotError("token does not match; policy not sealed")
        self._append("policy_seal", None, {"policy_sha256": ps, "lab_config_sha256": self.lab_config_sha(),
                                           "templates": sorted(policy["templates"]), "by": "interactive"})
        return {"policy_sha256": ps, "templates": sorted(policy["templates"])}

    # ------------------------------------------------------------------ templates
    @staticmethod
    def spec_from_template(tname: str, tpl: dict, hid: str, idea: str, universe_key: str,
                           strategy: dict, title: str = None) -> dict:
        if universe_key not in tpl["universes"]:
            raise AutopilotError(f"template {tname} has no universe '{universe_key}' "
                                 f"(allowed: {', '.join(sorted(tpl['universes']))})")
        spec = {"id": hid, "title": title or hid, "statement": idea,
                "universe": json.loads(json.dumps(tpl["universes"][universe_key])),
                "strategy": {"name": strategy.get("name"), "params": dict(strategy.get("params") or {})},
                "period": dict(tpl["period"]), "costs": dict(tpl["costs"]), "metrics": list(tpl["metrics"]),
                "pass_criteria": json.loads(json.dumps(tpl["pass_criteria"]))}
        if tpl.get("validation"):
            spec["validation"] = json.loads(json.dumps(tpl["validation"]))
        return spec

    def match(self, spec: dict, policy: dict, template: str = None) -> Tuple[Optional[str], List[str]]:
        """(template name, []) when the draft is exactly a template instance; (None, reasons) otherwise."""
        reasons = []
        names = [template] if template else sorted(policy["templates"])
        hid = spec.get("id")
        errs = integrity.validate_spec(self.lab, self.ctx, spec, hid)
        if errs:
            return None, ["draft is not valid: " + "; ".join(errs)]
        if str(spec.get("statement", "")).strip().upper().startswith("TODO") or len(str(spec.get("statement", ""))) < 10:
            return None, ["statement must be one falsifiable sentence"]
        norm = integrity.normalise_spec(self.lab, spec)
        auto_counts: Dict[str, int] = {}
        for p in self.auto_sealed().values():
            auto_counts[p.get("template")] = auto_counts.get(p.get("template"), 0) + 1
        for name in names:
            tpl = policy["templates"].get(name)
            if tpl is None:
                reasons.append(f"{name}: no such template in the sealed policy")
                continue
            st = spec.get("strategy") or {}
            params = st.get("params") or {}
            if st.get("name") not in tpl["strategies"]:
                reasons.append(f"{name}: strategy {st.get('name')} not allowed ({', '.join(tpl['strategies'])})")
                continue
            bad = self._param_problems(tpl, st)
            if bad:
                reasons.append(f"{name}: " + "; ".join(bad))
                continue
            if tpl.get("max_attempts") is not None and auto_counts.get(name, 0) >= int(tpl["max_attempts"]):
                reasons.append(f"{name}: max_attempts {tpl['max_attempts']} for this template reached")
                continue
            hit = None
            for ukey in tpl["universes"]:
                exp = self.spec_from_template(name, tpl, hid, spec.get("statement"), ukey, st, spec.get("title"))
                if integrity.canonical_json(integrity.normalise_spec(self.lab, exp)) == integrity.canonical_json(norm):
                    hit = ukey
                    break
            if hit is None:
                reasons.append(f"{name}: universe, period, costs, metrics, criteria or validation differ from "
                               f"the template (or extra keys are present)")
                continue
            return name, []
        return None, reasons

    def _param_problems(self, tpl: dict, st: dict) -> List[str]:
        params = st.get("params") or {}
        out = []
        if len(params) > tpl["max_params"]:
            out.append(f"{len(params)} params > max_params {tpl['max_params']}")
        if any(isinstance(v, (dict, list)) or v is None for v in params.values()):
            out.append("params must be scalars")
        if self.ctx is not None and st.get("name") in self.ctx.registry("strategy"):
            unknown = set(params) - set(getattr(self.ctx.lookup("strategy", st["name"]), "defaults", {}) or {})
            if unknown:
                out.append(f"strategy {st['name']} does not take params {sorted(unknown)}")
        return out

    # ------------------------------------------------------------------ fingerprints
    def fingerprint(self, spec: dict) -> str:
        norm = integrity.normalise_spec(self.lab, spec)
        return sha({k: norm.get(k) for k in ("universe", "strategy", "period", "costs", "validation")})[:16]

    def sealed_fingerprints(self) -> Dict[str, str]:
        out = {}
        for e in integrity.Ledger(self.lab.ledger_path).find("seal", phase="insample"):
            try:
                spec = integrity.load_sealed(self.lab, e["hypothesis_id"], "insample")[0]
            except integrity.IntegrityError:
                continue
            out[self.fingerprint(spec)] = e["hypothesis_id"]
        return out

    # ------------------------------------------------------------------ queue
    def queue_path(self, qid: str) -> Path:
        return self.queue_dir / f"{qid}.yaml"

    def queue_items(self) -> List[dict]:
        if not self.queue_dir.exists():
            return []
        items = []
        for p in sorted(self.queue_dir.glob("*.yaml")):
            d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            d.setdefault("id", p.stem)
            items.append(d)
        return items

    def _write_item(self, item: dict) -> None:
        self.queue_dir.mkdir(parents=True, exist_ok=True)
        self.queue_path(item["id"]).write_text(yaml.safe_dump(item, sort_keys=False, allow_unicode=True),
                                               encoding="utf-8")

    def set_status(self, qid: str, status: str, note: str = None) -> None:
        p = self.queue_path(qid)
        if not p.exists():
            return
        item = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        item["status"] = status
        item.setdefault("history", []).append({"at": _stamp(), "status": status, **({"note": note} if note else {})})
        self._write_item(item)

    def queue_add(self, qid: str, idea: str, priority: int = 5, template: str = None, universe: str = None,
                  strategy: str = None, params: dict = None, title: str = None) -> dict:
        if not _ID.match(qid or ""):
            raise ValueError("queue id must be kebab-case: lowercase letters, digits and '-' (2-64 chars)")
        if not isinstance(priority, int) or not 1 <= priority <= 9:
            raise ValueError("priority must be 1 (highest) .. 9 (lowest)")
        if not idea or len(idea.strip()) < 10:
            raise ValueError("--idea must be one falsifiable sentence")
        if self.queue_path(qid).exists():
            raise AutopilotError(f"queue item {qid} already exists")
        if self.lab.draft_path(qid).exists() or integrity.Ledger(self.lab.ledger_path).find("seal", qid):
            raise AutopilotError(f"hypothesis id {qid} is already drafted or sealed; choose a new id")
        item = {"id": qid, "idea": idea.strip(), "title": title or qid, "priority": priority, "status": "queued",
                "added_at": _stamp()}
        if template:
            policy = self.read_policy()
            tpl = (policy.get("templates") or {}).get(template)
            if tpl is None:
                raise AutopilotError(f"no template '{template}' in autopilot/policy.yaml")
            if not universe or not strategy:
                raise ValueError("--template needs --universe and --strategy")
            st = {"name": strategy, "params": params or {}}
            spec = self.spec_from_template(template, tpl, qid, item["idea"], universe, st, item["title"])
            errs = integrity.validate_spec(self.lab, self.ctx, spec, qid) + self._param_problems(tpl, st)
            if errs:
                raise AutopilotError("queued idea would not be a valid hypothesis:\n  - " + "\n  - ".join(errs))
            fp = self.fingerprint(spec)
            prior = self.sealed_fingerprints().get(fp)
            if prior:
                raise AutopilotError(f"the same universe/strategy/params/period/costs was already sealed as "
                                     f"'{prior}' (see qlab autopilot memory); a duplicate is not a new idea")
            for other in self.queue_items():
                if other.get("fingerprint") == fp and other.get("status") in ("queued", "drafted"):
                    raise AutopilotError(f"duplicate of queue item {other['id']}")
            item.update({"template": template, "universe": universe, "strategy": st, "fingerprint": fp})
        self._write_item(item)
        return item

    def queue_next(self) -> Optional[dict]:
        cands = [i for i in self.queue_items() if i.get("status") == "queued" and i.get("template")]
        cands.sort(key=lambda i: (int(i.get("priority", 5)), str(i.get("added_at", "")), i["id"]))
        return cands[0] if cands else None

    def draft_next(self) -> Optional[dict]:
        item = self.queue_next()
        if item is None:
            return None
        policy = self.sealed_policy()
        tpl = policy["templates"].get(item["template"])
        if tpl is None:
            self.set_status(item["id"], "refused", f"template {item['template']} is not in the sealed policy")
            raise AutopilotError(f"queue item {item['id']}: template {item['template']} is not in the sealed policy")
        spec = self.spec_from_template(item["template"], tpl, item["id"], item["idea"], item["universe"],
                                       item["strategy"], item.get("title"))
        path = self.lab.draft_path(item["id"])
        if path.exists():
            self.set_status(item["id"], "refused", "a draft with this id already exists")
            raise AutopilotError(f"hypotheses/{item['id']}.yaml already exists; queue item refused")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True), encoding="utf-8")
        self.set_status(item["id"], "drafted")
        return item

    # ------------------------------------------------------------------ auto seal
    def authorize_auto_seal(self, hid: str) -> dict:
        self.require_not_stopped()
        policy = self.sealed_policy()
        spec = integrity.read_draft(self.lab, hid)
        item = yaml.safe_load(self.queue_path(hid).read_text(encoding="utf-8")) if self.queue_path(hid).exists() else None
        name, reasons = self.match(spec, policy, (item or {}).get("template"))
        if name is None:
            if item is not None:
                self.set_status(hid, "refused", "; ".join(reasons)[:500])
            raise AutopilotError(f"auto seal of {hid} refused, the draft matches no pre-approved template:\n  - "
                                 + "\n  - ".join(reasons))
        self.check_budget()
        return {"template": name, "family": policy["templates"][name]["family"],
                "policy_sha256": self.policy_seal_entry()["payload"]["policy_sha256"]}

    def record_auto_seal(self, hid: str, auth: dict, seal_hash: str) -> None:
        self._append("auto_seal", hid, dict(auth, seal_hash=seal_hash))
        self.set_status(hid, "sealed")

    # ------------------------------------------------------------------ outcomes (failure memory)
    def sync_outcomes(self) -> List[dict]:
        """Append one outcome entry per recorded in-sample run that has none yet. Idempotent."""
        led = integrity.Ledger(self.lab.ledger_path)
        if led.verify():
            return []
        done = {e["hypothesis_id"] for e in self.entries("outcome")}
        auto = self.auto_sealed()
        new = []
        for run in led.find("run", phase="insample"):
            hid = run["hypothesis_id"]
            if hid in done:
                continue
            new.append(self._append("outcome", hid, self._outcome(run, auto.get(hid))))
            self.set_status(hid, "done")
            done.add(hid)
        if new:
            self.write_memory()
            self._check_error_streak()
        return new

    def _outcome(self, run: dict, auto: Optional[dict]) -> dict:
        hid = run["hypothesis_id"]
        rp = self.lab.result_dir(hid, "insample") / "result.json"
        res = {}
        try:
            if integrity.file_sha256(rp) == run["payload"]["result_sha256"]:
                res = json.loads(rp.read_text(encoding="utf-8"))
        except OSError:
            res = {}
        verdict = res.get("verdict") if res else ERROR
        failed = [f"gate {g['gate']} {g['status']}: {str(g.get('detail'))[:90]}" for g in res.get("gates", [])
                  if g.get("status") != PASS]
        failed += [f"criterion {c['metric']} {c['op']} {c['value']} {c['status']} (actual {_g(c.get('actual'))})"
                   for c in res.get("criteria", []) if c.get("status") != PASS]
        if not res:
            failed.append("result.json missing or modified")
        m = res.get("metrics") or {}
        spec = res.get("spec") or {}
        try:
            fp = self.fingerprint(integrity.load_sealed(self.lab, hid, "insample")[0])
        except integrity.IntegrityError:
            fp = None
        return {"verdict": verdict if verdict in (PASS, FAIL, ERROR) else ERROR, "auto": auto is not None,
                "template": (auto or {}).get("template"), "family": (auto or {}).get("family"),
                "statement": str(res.get("statement") or "")[:160],
                "strategy": spec.get("strategy"), "failed": failed[:6],
                "stats": {k: m.get(k) for k in ("sharpe", "dsr", "max_drawdown", "n_trades", "cagr")},
                "fingerprint": fp, "run_ts": run.get("ts")}

    def outcomes(self) -> List[dict]:
        return self.entries("outcome")

    def rejected(self) -> List[dict]:
        return [e for e in self.outcomes() if e["payload"]["verdict"] != PASS]

    def memory_lines(self, last: int = None) -> List[str]:
        rows = self.rejected()
        holds = {e["hypothesis_id"] for e in self.entries("redteam") if e["payload"]["stance"] == "HOLD"}
        rows = rows[-last:] if last else rows
        out = []
        for e in rows:
            p = e["payload"]
            st = p.get("strategy") or {}
            s = p.get("stats") or {}
            f = lambda k: "null" if s.get(k) is None else f"{s[k]:.3g}"
            first = (p.get("failed") or ["?"])[0]
            out.append(f"- {e['hypothesis_id']} [{p['verdict']}{', redteam HOLD' if e['hypothesis_id'] in holds else ''}] "
                       f"{p.get('statement')} | {st.get('name')} {json.dumps(st.get('params') or {}, sort_keys=True)} "
                       f"| failed: {first} | sharpe={f('sharpe')} dsr={f('dsr')} maxdd={f('max_drawdown')} "
                       f"trades={f('n_trades')}")
        return out

    def write_memory(self) -> Path:
        lines = ["# Failure memory (generated by qlab from autopilot/ledger.jsonl; do not edit)", "",
                 "Rejected hypotheses (FAIL or ERROR). Read this before drafting: do not resubmit an idea that",
                 "only changes a parameter of a rejected one without a new, falsifiable reason.", ""]
        lines += self.memory_lines() or ["(none yet)"]
        self.dir.mkdir(parents=True, exist_ok=True)
        self.memory_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return self.memory_path

    # ------------------------------------------------------------------ red team
    def record_redteam(self, hid: str, stance: str, objections: List[str]) -> dict:
        self.sync_outcomes()
        outs = [e for e in self.outcomes() if e["hypothesis_id"] == hid]
        if not outs:
            raise AutopilotError(f"{hid} has no recorded in-sample run; the red team audits run results only")
        stance = (stance or "").strip().upper()
        if stance not in ("AGREE", "HOLD"):
            raise ValueError("--stance must be agree or hold (the red team can never upgrade a verdict)")
        valid, bad = [], []
        for o in objections or []:
            m = re.match(r"^\s*([a-z_]+)\s*:\s*(.+)$", o or "", re.S)
            if not m or m.group(1) not in OBJECTION_CATEGORIES or len(m.group(2).strip()) < MIN_OBJECTION_CHARS:
                bad.append(o)
            elif m.group(2).strip().lower() not in {v["text"].lower() for v in valid}:
                valid.append({"category": m.group(1), "text": m.group(2).strip()[:400]})
        forced = None
        if len(valid) < MIN_OBJECTIONS:
            forced = (f"only {len(valid)} valid objection(s); {MIN_OBJECTIONS} concrete ones "
                      f"('category: text', >= {MIN_OBJECTION_CHARS} chars) are required before agreeing")
            stance = "HOLD"
        payload = {"stance": stance, "python_verdict": outs[0]["payload"]["verdict"], "objections": valid,
                   "rejected_objections": len(bad), "forced_hold": forced}
        self._append("redteam", hid, payload)
        self.write_memory()
        return payload

    def redteam_notes(self, hid: str) -> List[dict]:
        return [e["payload"] for e in self.entries("redteam") if e["hypothesis_id"] == hid]

    def paper_block(self, hid: str) -> Optional[str]:
        notes = self.redteam_notes(hid)
        if any(n["stance"] == "HOLD" for n in notes):
            return f"red-team HOLD on '{hid}' (autopilot/ledger.jsonl); paper trading is blocked for this id"
        if hid in self.auto_sealed() and not any(n["stance"] == "AGREE" for n in notes):
            return f"'{hid}' was sealed by the autopilot and has no red-team AGREE note; paper trading is blocked"
        return None

    # ------------------------------------------------------------------ stops
    def stop_record(self) -> Optional[dict]:
        last = None
        for e in self.ledger.entries():
            if e["event"] == "stop":
                last = e
            elif e["event"] == "resume":
                last = None
        return last

    def stop(self, kind: str, reason: str) -> dict:
        assert kind in STOP_KINDS
        until = None
        if kind == "budget":
            now = _utcnow()
            until = _stamp(datetime(now.year, now.month, now.day, tzinfo=timezone.utc) + timedelta(days=1))
        cur = self.stop_record()
        if cur is None or cur["payload"].get("kind") != kind:
            self._append("stop", None, {"kind": kind, "reason": reason[:600], "until": until})
        self.dir.mkdir(parents=True, exist_ok=True)
        rec = {"kind": kind, "reason": reason[:600], "until": until, "at": _stamp()}
        self.stop_path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
        return rec

    def stopped(self) -> Optional[dict]:
        """Current stop or None. Expired budget stops are lifted here (and logged)."""
        rec = self.stop_record()
        if rec is None:
            if self.stop_path.exists():  # a marker without a ledger record still stops (fail closed)
                try:
                    return json.loads(self.stop_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    return {"kind": "tamper", "reason": "unreadable STOPPED marker"}
            return None
        p = rec["payload"]
        if p.get("kind") == "budget" and p.get("until") and _stamp() >= p["until"]:
            self._append("resume", None, {"by": "budget-reset", "kind": "budget"})
            if self.stop_path.exists():
                self.stop_path.unlink()
            return None
        if not self.stop_path.exists():  # someone removed the marker: put it back and treat as tamper
            return self.stop("tamper", f"STOPPED marker was removed while stopped ({p.get('kind')}: {p.get('reason')})")
        return p

    def require_not_stopped(self) -> None:
        s = self.stopped()
        if s:
            raise AutopilotError(f"autopilot is STOPPED ({s.get('kind')}): {s.get('reason')}")

    def resume(self, reason: str) -> None:
        if not human_present():
            raise AutopilotError("resuming the autopilot needs a human at an interactive terminal")
        cur = self.stopped()
        if cur is None:
            raise AutopilotError("autopilot is not stopped")
        if ask("Type RESUME to clear the stop: ").strip() != "RESUME":
            raise AutopilotError("not resumed")
        self._append("resume", None, {"by": "interactive", "kind": cur.get("kind"), "reason": reason or ""})
        if self.stop_path.exists():
            self.stop_path.unlink()

    def error_streak(self) -> int:
        n = 0
        for e in reversed(self.outcomes()):
            if not e["payload"].get("auto"):
                continue
            if e["payload"]["verdict"] != ERROR:
                break
            n += 1
        return n

    def _check_error_streak(self) -> None:
        n = self.error_streak()
        if n >= self.max_consecutive_errors:
            self.stop("errors", f"{n} consecutive autopilot runs ended in ERROR")

    # ------------------------------------------------------------------ models
    @staticmethod
    def vendor(model: Optional[str]) -> Optional[str]:
        if not model or model == "inherit":
            return None
        if model.startswith("custom:"):
            return model
        head = re.match(r"^[a-z]+", model)
        head = head.group(0) if head else model
        return VENDOR_PREFIX.get(head, head)

    def model_check(self) -> Tuple[bool, str]:
        d = self.lab.root / ".factory" / "droids"
        try:
            r = mdl.read_frontmatter_models((d / "researcher.md").read_text(encoding="utf-8"))["model"]
            t = mdl.read_frontmatter_models((d / "redteam.md").read_text(encoding="utf-8"))["model"]
        except (OSError, mdl.ModelsError) as exc:
            return False, f"cannot read researcher/redteam droid models: {exc}"
        vr, vt = self.vendor(r), self.vendor(t)
        if vr is None or vt is None:
            return False, f"researcher={r} redteam={t}: both must pin a model (not inherit) to prove different vendors"
        if vr == vt:
            return False, f"researcher={r} and redteam={t} are the same vendor ({vr}); the red team must differ"
        return True, f"researcher={r} ({vr}) redteam={t} ({vt})"

    # ------------------------------------------------------------------ preflight
    def preflight(self) -> List[str]:
        """Checks before an unattended cycle. Returns lines; raises AutopilotError when it must not run."""
        lines = []
        probs = self.ledger.verify()
        if probs:
            self._stop_marker_only("tamper", "autopilot ledger: " + "; ".join(probs))
            raise AutopilotError("autopilot ledger is broken: " + "; ".join(probs))
        self.require_not_stopped()
        check = integrity.verify_lab(self.lab)
        if not check["ok"]:
            self.stop("verify", "qlab verify failed: " + "; ".join(check["problems"])[:500])
            raise AutopilotError("qlab verify failed; autopilot STOPPED:\n  - " + "\n  - ".join(check["problems"]))
        self.sync_outcomes()
        self.require_not_stopped()  # the sync may have hit the error streak
        try:
            self.sealed_policy()
        except TamperError as exc:
            self.stop("tamper", str(exc))
            raise AutopilotError(f"{exc}; autopilot STOPPED") from None
        ok, msg = self.model_check()
        if not ok:
            raise AutopilotError(msg)
        b = self.budget()
        if b["left"] <= 0:
            self.stop("budget", f"daily attempt budget used: {b['used']}/{b['limit']} on {b['day']} UTC")
            raise AutopilotError(f"daily attempt budget used ({b['used']}/{b['limit']}); stopped until 00:00 UTC")
        lines.append(f"PREFLIGHT OK  budget {b['used']}/{b['limit']} today ({b['day']} UTC)  {msg}")
        nxt = self.queue_next()
        lines.append(f"  next queue item: {nxt['id']} (priority {nxt.get('priority')})" if nxt else "  queue: empty")
        return lines

    def _stop_marker_only(self, kind, reason):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.stop_path.write_text(json.dumps({"kind": kind, "reason": reason[:600], "at": _stamp()}, indent=2) + "\n",
                                  encoding="utf-8")

    # ------------------------------------------------------------------ status / digest
    def status_lines(self) -> List[str]:
        probs = self.ledger.verify()
        if probs:
            return ["AUTOPILOT ledger BROKEN: " + "; ".join(probs)]
        self.sync_outcomes()
        s = self.stopped()
        lines = [f"AUTOPILOT {'STOPPED (' + str(s.get('kind')) + '): ' + str(s.get('reason')) if s else 'ready'}"]
        ent = self.policy_seal_entry()
        try:
            self.sealed_policy()
            pol = f"sealed {ent['payload']['policy_sha256'][:12]} templates={','.join(ent['payload']['templates'])}"
        except TamperError as exc:
            pol = f"CHANGED SINCE SEAL ({exc})"
        except AutopilotError:
            pol = "not sealed" if ent is None else "missing"
        lines.append(f"  policy: {pol}")
        try:
            b = self.budget()
            lines.append(f"  budget: {b['used']}/{b['limit']} in-sample seals on {b['day']} UTC")
        except AutopilotError as exc:
            lines.append(f"  budget: {exc}")
        lines.append(f"  consecutive auto ERRORs: {self.error_streak()}/{self.config.get('max_consecutive_errors')}")
        counts: Dict[str, int] = {}
        for i in self.queue_items():
            counts[i.get("status", "?")] = counts.get(i.get("status", "?"), 0) + 1
        lines.append("  queue: " + (" ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "empty"))
        outs = self.outcomes()
        lines.append(f"  runs recorded: {len(outs)}  rejected: {len(self.rejected())}")
        notes = self.entries("redteam")
        pending = [h for h in self.auto_sealed() if h in {o['hypothesis_id'] for o in outs}
                   and not self.redteam_notes(h)]
        lines.append(f"  redteam: AGREE={sum(n['payload']['stance'] == 'AGREE' for n in notes)} "
                     f"HOLD={sum(n['payload']['stance'] == 'HOLD' for n in notes)} "
                     f"pending={','.join(pending) or 'none'}")
        lines.append("  models: " + self.model_check()[1])
        return lines

    def write_digest(self, day: str = None) -> Tuple[Path, List[str]]:
        day = day or self.today()
        self.sync_outcomes()
        led = integrity.Ledger(self.lab.ledger_path)
        runs = {e["hypothesis_id"] for e in led.find("run", phase="insample") if str(e["ts"]).startswith(day)}
        seals = [e["hypothesis_id"] for e in led.find("seal", phase="insample") if str(e["ts"]).startswith(day)]
        auto = self.auto_sealed()
        lines = [f"# Autopilot digest {day} (UTC)", "",
                 "Generated by `qlab autopilot digest`. Verdicts are decided by Python from sealed criteria.", "",
                 "## Status", ""] + [ln.strip() for ln in self.status_lines()] + ["", "## Seals today", ""]
        lines += [f"- {h} ({'auto, template ' + auto[h]['template'] if h in auto else 'interactive'})" for h in seals] \
            or ["(none)"]
        lines += ["", "## Runs today", ""]
        rows = [e for e in self.outcomes() if e["hypothesis_id"] in runs]
        for e in rows:
            p = e["payload"]
            notes = self.redteam_notes(e["hypothesis_id"])
            rt = notes[-1]["stance"] if notes else "no note"
            s = p.get("stats") or {}
            lines.append(f"- **{e['hypothesis_id']}**: {p['verdict']}, red team {rt}; sharpe={_g(s.get('sharpe'))} "
                         f"dsr={_g(s.get('dsr'))} maxdd={_g(s.get('max_drawdown'))}; {p.get('statement')}")
            lines += [f"  - {f}" for f in p.get("failed") or []]
        if not rows:
            lines.append("(none)")
        stops = [e for e in self.ledger.entries() if e["event"] in ("stop", "resume") and str(e["ts"]).startswith(day)]
        lines += ["", "## Stops and resumes", ""]
        lines += [f"- {e['ts']} {e['event']} {e['payload'].get('kind')}: {e['payload'].get('reason', e['payload'].get('by'))}"
                  for e in stops] or ["(none)"]
        lines += ["", "Backtests are hypothetical, not proof of future performance and not investment advice."]
        self.digest_dir.mkdir(parents=True, exist_ok=True)
        path = self.digest_dir / f"{day}.md"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        summary = [f"DIGEST {day}: seals={len(seals)} runs={len(rows)} "
                   f"rejected={sum(1 for e in rows if e['payload']['verdict'] != PASS)}",
                   f"  file: autopilot/digests/{day}.md"]
        return path, summary

    # ------------------------------------------------------------------ internals
    def _append(self, event: str, hid: Optional[str], payload: dict) -> dict:
        self.dir.mkdir(parents=True, exist_ok=True)
        return self.ledger.append(event, hid, None, payload)


class TamperError(AutopilotError):
    pass
