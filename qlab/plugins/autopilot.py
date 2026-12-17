"""autopilot - unattended research: hypothesis queue, failure memory, daily attempt budget,
pre-approved auto seal, red-team HOLD and safety stops.

Mount it AFTER ``pipeline.default`` and ``paper.engine`` in lab.yaml. It:

* REFUSES an auto seal once ``config.autopilot.daily_budget`` in-sample seals (interactive ones
  included) were made that UTC day; with ``budget_applies_to: all`` it also wraps the ``pipeline``
  service so interactive seals over the budget are REFUSED too,
* wraps ``paper_engine`` so ``paper start`` is REFUSED for a hypothesis with a red-team HOLD, or an
  auto-sealed hypothesis without a red-team AGREE note,
* appends a run outcome (the failure memory) to ``autopilot/ledger.jsonl`` after every in-sample run
  and stops the autopilot after ``max_consecutive_errors`` ERROR runs in a row,
* adds the CLI commands ``qlab queue ...`` and ``qlab autopilot ...``.

Rules live in ``_autopilot_state.py``; this file only wires them in. See docs/automation-unattended.md.
"""
from __future__ import annotations

from qlab.core.paper import PaperError
from qlab.plugins._autopilot_state import OBJECTION_CATEGORIES, State


class BudgetedPipeline:
    """The mounted pipeline, with the daily attempt budget checked before each in-sample seal
    (only when ``budget_applies_to: all``; auto seals are always checked)."""

    def __init__(self, inner, state: State) -> None:
        self._inner, self._state = inner, state

    def seal(self, hid: str, phase: str = "insample") -> dict:
        if phase == "insample":
            self._state.check_budget()
        return self._inner.seal(hid, phase)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class HoldAwarePaperEngine:
    """The mounted paper engine; refuses to start a session the red team put on HOLD."""

    def __init__(self, inner, state: State) -> None:
        self._inner, self._state = inner, state

    def start(self, hid: str, *a, **kw):
        reason = self._state.paper_block(hid)
        if reason:
            raise PaperError(reason)
        return self._inner.start(hid, *a, **kw)

    def __getattr__(self, name):
        return getattr(self._inner, name)


# ---------------------------------------------------------------------------- CLI commands
def _params(text):
    out = {}
    for kv in (text or "").split(","):
        if kv.strip():
            k, v = kv.split("=", 1)
            v = v.strip()
            try:
                out[k.strip()] = float(v) if "." in v else int(v)
            except ValueError:
                out[k.strip()] = v
    return out


def _state(args):
    from qlab import cli
    lab, ctx = cli._ctx(args)
    return ctx.get("autopilot")


def _emit(lines, args):
    from qlab import cli
    cli.emit(lines, getattr(args, "brief", False))
    return cli.EXIT_OK


def _item_line(i):
    tpl = f" template={i['template']} universe={i.get('universe')} strategy={(i.get('strategy') or {}).get('name')}" \
        if i.get("template") else " (manual: no template)"
    return f"  {i['id']:<28} p{i.get('priority')} {i.get('status'):<8}{tpl} | {i.get('idea')}"


class QueueCommand:
    help = "hypothesis backlog for the autopilot: add | next | list"

    @staticmethod
    def add_arguments(p):
        sub = p.add_subparsers(dest="queue_action", required=True)
        a = sub.add_parser("add", help="add an idea (written only by this command)")
        a.add_argument("id")
        a.add_argument("--idea", required=True, help="one falsifiable sentence (the future statement)")
        a.add_argument("--priority", type=int, default=5, help="1 (highest) .. 9 (lowest)")
        a.add_argument("--title")
        a.add_argument("--template", help="policy template; needed for unattended drafting and auto seal")
        a.add_argument("--universe", help="universe key of the template")
        a.add_argument("--strategy")
        a.add_argument("--params", help="k=v,k=v")
        a.add_argument("--brief", action="store_true")
        n = sub.add_parser("next", help="show (or --draft) the highest-priority queued item")
        n.add_argument("--draft", action="store_true", help="write hypotheses/<id>.yaml from its template")
        n.add_argument("--brief", action="store_true")
        ls = sub.add_parser("list", help="all queue items")
        ls.add_argument("--brief", action="store_true")

    @staticmethod
    def run(args):
        st = _state(args)
        if args.queue_action == "add":
            item = st.queue_add(args.id, args.idea, args.priority, args.template, args.universe,
                                args.strategy, _params(args.params), args.title)
            return _emit([f"QUEUED {item['id']}", _item_line(item)], args)
        if args.queue_action == "list":
            items = sorted(st.queue_items(), key=lambda i: (int(i.get("priority", 5)), str(i.get("added_at")), i["id"]))
            return _emit([f"QUEUE {len(items)} item(s)"] + [_item_line(i) for i in items], args)
        if args.draft:
            st.require_not_stopped()
            item = st.draft_next()
            if item is None:
                return _emit(["QUEUE EMPTY: no queued item with a template"], args)
            return _emit([f"DRAFTED {item['id']} -> hypotheses/{item['id']}.yaml",
                          f"Next: python -m qlab autopilot seal {item['id']} --brief"], args)
        item = st.queue_next()
        return _emit(["QUEUE EMPTY: no queued item with a template"] if item is None else
                     ["NEXT", _item_line(item)], args)


class AutopilotCommand:
    help = "unattended research: status | preflight | policy | seal | memory | redteam | digest | resume"

    @staticmethod
    def add_arguments(p):
        sub = p.add_subparsers(dest="ap_action", required=True)
        for name, hlp in (("status", "stop state, policy, budget, error streak, queue, red-team notes"),
                          ("preflight", "checks before an unattended cycle; writes STOPPED on safety stops")):
            s = sub.add_parser(name, help=hlp)
            s.add_argument("--brief", action="store_true")
        s = sub.add_parser("policy", help="show the policy and its token, or seal it (human, terminal only)")
        s.add_argument("policy_action", choices=["show", "seal"])
        s.add_argument("--brief", action="store_true")
        s = sub.add_parser("seal", help="auto seal a draft that exactly matches a sealed policy template")
        s.add_argument("id")
        s.add_argument("--brief", action="store_true")
        s = sub.add_parser("memory", help="rejected hypotheses (failure memory); read before drafting")
        s.add_argument("--last", type=int, default=None)
        s.add_argument("--brief", action="store_true")
        s = sub.add_parser("redteam", help="record the red team's note (agree | hold) with >= 3 objections")
        s.add_argument("id")
        s.add_argument("--stance", required=True, choices=["agree", "hold", "AGREE", "HOLD"])
        s.add_argument("--objection", action="append", default=[],
                       help=f"'category: text', category one of {', '.join(OBJECTION_CATEGORIES)}")
        s.add_argument("--brief", action="store_true")
        s = sub.add_parser("digest", help="write autopilot/digests/<UTC date>.md")
        s.add_argument("--date", default=None)
        s.add_argument("--brief", action="store_true")
        s = sub.add_parser("resume", help="clear a safety stop (human, terminal only)")
        s.add_argument("--reason", default="")

    @staticmethod
    def run(args):
        from qlab import cli
        st = _state(args)
        a = args.ap_action
        if a == "status":
            return _emit(st.status_lines(), args)
        if a == "preflight":
            return _emit(st.preflight(), args)
        if a == "policy":
            if args.policy_action == "seal":
                out = st.seal_policy()
                return _emit([f"POLICY SEALED sha256={out['policy_sha256'][:16]}.. templates={','.join(out['templates'])}"],
                             args)
            policy = st.read_policy()
            errs = st.policy_problems(policy)
            from qlab.plugins._autopilot_state import sha
            lines = [f"POLICY autopilot/policy.yaml sha256={sha(policy)[:16]}.. token={sha(policy)[:10]}"]
            for name, t in sorted((policy.get("templates") or {}).items()):
                lines.append(f"  {name}: family={t.get('family')} universes={','.join(t.get('universes') or {})} "
                             f"strategies={','.join(t.get('strategies') or [])} max_params={t.get('max_params')} "
                             f"period={(t.get('period') or {}).get('start')}..{(t.get('period') or {}).get('end')}")
            lines += [f"  problem: {e}" for e in errs]
            lines.append("Seal it yourself in a terminal: python -m qlab autopilot policy seal")
            return _emit(lines, args)
        if a == "seal":
            auth = st.authorize_auto_seal(args.id)
            out = st.ctx.get("pipeline").seal(args.id, "insample")
            st.record_auto_seal(args.id, auth, out["seal_hash"])
            return _emit([f"AUTO-SEALED {args.id} template={auth['template']} family={auth['family']} "
                          f"sha256={out['seal_hash'][:16]}.. attempt={out['attempt_no']}",
                          f"Next: commit and push the seal, then python -m qlab run {args.id} --sealed-only --brief"],
                         args)
        if a == "memory":
            st.sync_outcomes()
            rows = st.memory_lines(args.last)
            return _emit([f"FAILURE MEMORY {len(st.rejected())} rejected (newest last)"] + (rows or ["  (none)"]), args)
        if a == "redteam":
            p = st.record_redteam(args.id, args.stance, args.objection)
            lines = [f"REDTEAM {args.id}: {p['stance']} (Python verdict stays {p['python_verdict']})"]
            if p["forced_hold"]:
                lines.append(f"  forced HOLD: {p['forced_hold']}")
            if p["stance"] == "HOLD":
                lines.append("  paper trading is blocked for this id")
            return _emit(lines, args)
        if a == "digest":
            _, lines = st.write_digest(args.date)
            return _emit(lines, args)
        if a == "resume":
            st.resume(args.reason)
            print("AUTOPILOT resumed")
            return cli.EXIT_OK
        raise ValueError(a)


def apply(ctx, config):
    state = State(ctx.lab, ctx, config)
    scope = state.config.get("budget_applies_to", "auto")
    if scope not in ("auto", "all"):
        raise ValueError("config.autopilot.budget_applies_to must be 'auto' or 'all'")
    ctx.provide("autopilot", state)
    if scope == "all":
        if not ctx.has("pipeline"):
            raise LookupError("autopilot with budget_applies_to: all must be listed after the pipeline plugin")
        ctx.provide("pipeline", BudgetedPipeline(ctx.get("pipeline"), state), replace=True)
    if ctx.has("paper_engine"):
        ctx.provide("paper_engine", HoldAwarePaperEngine(ctx.get("paper_engine"), state), replace=True)

    def on_verdict(hypothesis_id, phase, verdict):
        if phase == "insample":
            state.sync_outcomes()

    ctx.on("verdict.decided", on_verdict)
    ctx.register("cli", "queue", QueueCommand)
    ctx.register("cli", "autopilot", AutopilotCommand)
