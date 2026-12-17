"""Command line used by the Factory skills: python -m qlab <command> ...

Every command prints the paths it wrote so the chat can link or open them.
"""
from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from pathlib import Path

from qlab.core import integrity, summary
from qlab.core.context import UnknownEvent
from qlab.core.lab import REQUIRED_GATES, Lab, LabError, find_root, required_gates_for
from qlab.core.loader import build_context, entry_points

EXIT_OK, EXIT_INTEGRITY, EXIT_USAGE, EXIT_RUN_ERROR = 0, 1, 2, 3
BRIEF_CAP = 1400  # chars; --brief output never exceeds this, so a droid reads a few hundred tokens
DISCLAIMER = "Backtest results are not proof of future performance and not investment advice."


def cap_text(text: str, cap: int = BRIEF_CAP) -> str:
    """Trim to whole lines so the result is at most `cap` characters, saying what was cut."""
    if len(text) <= cap:
        return text
    lines, out, used = text.splitlines(), [], 0
    for i, ln in enumerate(lines):
        tail = f"... +{len(lines) - i} more line(s); rerun without --brief for all"
        if used + len(ln) + 1 + len(tail) > cap:
            out.append(tail[:cap - used] if used < cap else "")
            break
        out.append(ln)
        used += len(ln) + 1
    return "\n".join(out)[:cap]


def emit(lines, brief: bool) -> None:
    text = "\n".join(lines)
    print(cap_text(text) if brief else text)


def _rel(lab, path) -> str:
    """Path relative to the lab root, with forward slashes (short and machine independent)."""
    try:
        return Path(path).resolve().relative_to(lab.root).as_posix()
    except (ValueError, OSError):
        return str(path)


def _fmt(v, nd=4):
    return "null" if v is None else (f"{v:.{nd}g}" if isinstance(v, float) else str(v))


def _ctx(args):
    lab = Lab(find_root(args.root))
    return lab, build_context(lab)


def headless() -> bool:
    """No screen to show a browser on: cloud droids, CI, SSH sessions (or QLAB_NO_BROWSER=1)."""
    import os
    if os.environ.get("QLAB_NO_BROWSER") or os.environ.get("CI"):
        return True
    return sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _open(path: str, shown: str = None) -> str:
    """Open a report in the browser when there is a screen; otherwise only say where it is."""
    shown = shown or path
    if headless():
        return f"(headless: not opening a browser; the file is {shown})"
    try:
        webbrowser.open(Path(path).resolve().as_uri())
        return "(opened in the browser)"
    except Exception:
        return f"(could not open a browser; the file is {shown})"


CONFIRM_LEN = 10


def draft_token(lab, ctx, hid: str, shown: bool = False):
    """(normalised spec, token). The token is the first CONFIRM_LEN hex chars of the SHA-256 the
    in-sample seal will have, so it changes whenever the draft (or a lab default it uses) changes."""
    spec = integrity.read_draft(lab, hid)
    errs = integrity.validate_spec(lab, ctx, spec, hid)
    if errs:
        raise integrity.SealError("hypothesis is not valid:\n  - " + "\n  - ".join(errs))
    spec = integrity.normalise_spec(lab, spec)
    if shown:  # ledger.attempts records every variant shown to the user as an attempt (if mounted)
        try:
            ctx.emit("hypothesis.shown", hypothesis_id=hid, spec=spec)
        except UnknownEvent:
            pass
    return spec, integrity.sha256_hex(integrity.canonical_json(spec))[:CONFIRM_LEN]


def require_confirmation(lab, ctx, hid: str, given) -> None:
    """Sealing from the CLI needs the token printed by `qlab show` / `qlab new`: the spec was shown
    and has not changed since. Agents must get the user's explicit yes before passing it."""
    _, token = draft_token(lab, ctx, hid)
    if not given:
        raise integrity.SealError(
            f"sealing {hid} needs confirmation. Show the spec to the user (python -m qlab show {hid} --brief), "
            f"wait for an explicit yes, then pass --confirm <token>.")
    if str(given).strip().lower() != token:
        raise integrity.SealError(
            f"--confirm {given} does not match the current draft of {hid} (it changed since it was shown). "
            f"Show it again: python -m qlab show {hid} --brief")


def _costs_lines(spec):
    """Costs as the engines charge them: (fee + slippage) bps per unit of turnover, so buying and
    later selling the same notional costs twice that. Multi-asset universes use per-class models."""
    models = spec.get("cost_models") or {}
    if not models:
        c = spec.get("costs") or {}
        side = float(c.get("fee_bps", 0)) + float(c.get("slippage_bps", 0))
        return [f"  costs: fee {_fmt(c.get('fee_bps'))} + slippage {_fmt(c.get('slippage_bps'))} = {side:g} bps "
                f"per side (per unit of turnover); full round trip in+out = {2 * side:g} bps"]
    out = ["  costs per asset class (bps per side per unit of turnover; round trip = 2x):"]
    for ac, m in sorted(models.items()):
        s2 = float(m.get("fee_bps", 0)) + float(m.get("slippage_bps", 0))
        extra = "".join(f", {k.replace('_bps_annual', '')} {float(m[k]):g} bps/yr"
                        for k in ("borrow_bps_annual", "funding_bps_annual") if float(m.get(k) or 0))
        out.append(f"    {ac}: fee {float(m.get('fee_bps', 0)):g} + slippage {float(m.get('slippage_bps', 0)):g} "
                   f"= {s2:g} per side, {2 * s2:g} round trip{extra}")
    return out


def spec_lines(lab, spec, token):
    u = spec.get("universe") or {}
    if "assets" in u:
        assets = ", ".join(f"{a['symbol']}({a.get('asset_class')})" for a in u["assets"][:12])
        more = f" +{len(u['assets']) - 12}" if len(u["assets"]) > 12 else ""
        surv = u.get("survivorship") or {}
        surv_s = next((k for k in ("membership", "static") if k in surv), surv.get("mode") or ("set" if surv else "MISSING"))
        uni_s = f"{assets}{more}; base {u.get('base_currency')}; survivorship {surv_s}"
    else:
        uni_s = f"{','.join(u.get('symbols') or [])} {u.get('timeframe', '')} from {u.get('source')}"
    st = spec.get("strategy") or {}
    crit = "; ".join(f"{c['metric']} {c['op']} {c['value']}" for c in spec.get("pass_criteria") or [])
    lines = [f"SPEC {spec.get('id')} (draft, not sealed)",
             f"  statement: {spec.get('statement')}",
             f"  universe: {uni_s}",
             f"  period: {spec['period']['start']} .. {spec['period']['end']}  (holdout from {lab.settings.get('holdout_start')} stays locked)",
             f"  strategy: {st.get('name')} {json.dumps(st.get('params') or {}, sort_keys=True)}"]
    lines += _costs_lines(spec)
    lines.append(f"  pass criteria: {crit or 'NONE'}")
    if spec.get("validation"):
        lines.append("  validation: " + ", ".join(sorted(k for k in spec["validation"] if k != "param_grid")))
    lines.append(f"  confirm: {token}   (= first {CONFIRM_LEN} hex of the future seal hash)")
    lines.append("Show this to the user and WAIT for an explicit yes. Sealing is final; any later change is a new attempt.")
    lines.append(f"After yes: python -m qlab run {spec.get('id')} --confirm {token} --brief")
    return lines


def cmd_show(args):
    lab, ctx = _ctx(args)
    spec, token = draft_token(lab, ctx, args.id, shown=True)
    emit(spec_lines(lab, spec, token), args.brief)
    return EXIT_OK


def cmd_new(args):
    lab, ctx = _ctx(args)
    overrides = {}
    if args.from_file:
        import yaml
        base = yaml.safe_load(lab.resolve(args.from_file).read_text(encoding="utf-8")) or {}
        base.pop("id", None)
        overrides.update(base)
        args.title = args.title or base.get("title")
        args.statement = args.statement or base.get("statement")
    if args.symbols:
        overrides["universe"] = {"source": args.source, "symbols": args.symbols.split(","),
                                 "timeframe": args.timeframe,
                                 "options": {"path": "data/sample/{symbol}_{timeframe}.csv"} if args.source == "csv" else {}}
    if args.strategy:
        params = {}
        for kv in (args.params or "").split(","):
            if kv.strip():
                k, v = kv.split("=", 1)
                params[k.strip()] = float(v) if "." in v else int(v)
        overrides["strategy"] = {"name": args.strategy, "params": params}
    path = ctx.get("pipeline").draft(args.id, args.title or "", args.statement or "", overrides, args.force)
    print(f"Draft written: {_rel(lab, path)}")
    try:
        spec, token = draft_token(lab, ctx, args.id, shown=True)
        emit(spec_lines(lab, spec, token), True)
    except integrity.SealError as exc:  # e.g. TODO statement: fix the draft, then `qlab show`
        print(f"Draft not ready to seal yet: {exc}")
        print(f"Edit hypotheses/{args.id}.yaml, then: python -m qlab show {args.id} --brief")
    return EXIT_OK


def cmd_seal(args):
    lab, ctx = _ctx(args)
    if args.phase == "insample":
        require_confirmation(lab, ctx, args.id, args.confirm)
    out = ctx.get("pipeline").seal(args.id, args.phase)
    print(f"SEALED {args.id} ({args.phase})")
    print(f"  sha256     : {out['seal_hash']}")
    print(f"  attempt no : {out['attempt_no']} (lab-wide count used for the Deflated Sharpe Ratio)")
    print(f"  sealed file: {out['path']}")
    print("Sealed files are immutable. Any change = a new hypothesis id = another attempt.")
    return EXIT_OK


def _backtest(lab, ctx, hid, phase):
    """Run once and apply the core re-check. Returns (verdict, pipeline output)."""
    out = ctx.get("pipeline").run(hid, phase)
    # Core re-check, independent of which pipeline/gates are mounted.
    check = integrity.verify_lab(lab)
    ev = integrity.Ledger(lab.ledger_path).find("run", hid, phase)
    verdict = out["verdict"]
    try:
        required = required_gates_for(integrity.load_sealed(lab, hid, phase)[0])
    except integrity.IntegrityError:
        required = REQUIRED_GATES
    if not ev or not set(required) <= set(ev[0]["payload"].get("gates_seen") or []) or not check["ok"]:
        verdict = "ERROR"
    return verdict, out


def _backtest_lines(hid, phase, verdict, out, brief):
    m = out["metrics"]
    keys = [k for k in ("sharpe", "cagr", "max_drawdown", "n_trades", "dsr", "n_trials") if k in m]
    metrics = "  ".join(f"{k}={_fmt(m[k])}" for k in keys)
    if brief:
        lines = [f"VERDICT {hid} ({phase}): {verdict}"]
        bad_g = [g for g in out["gates"] if g["status"] != "PASS"]
        bad_c = [c for c in out["criteria"] if c["status"] != "PASS"]
        lines += [f"  gate {g['gate']} {g['status']}: {str(g['detail'])[:120]}" for g in bad_g]
        lines += [f"  criterion {c['metric']} {c['op']} {c['value']}: {c['status']}" for c in bad_c]
        if not bad_g and not bad_c:
            lines.append(f"  all {len(out['gates'])} gates and {len(out['criteria'])} criteria PASS")
        lines.append("  " + metrics)
        return lines
    lines = [f"VERDICT {hid} ({phase}): {verdict}   (decided by Python from sealed criteria)"]
    for g in out["gates"]:
        lines.append(f"  gate {g['gate']:<20} {g['status']:<5} {g['detail']}")
    for c in out["criteria"]:
        lines.append(f"  criterion {c['metric']} {c['op']} {c['value']}: {c['status']} ({c['detail']})")
    lines.append("  " + metrics)
    lines.append(f"Result: {out['result_path']}")
    return lines


def cmd_backtest(args):
    lab, ctx = _ctx(args)
    verdict, out = _backtest(lab, ctx, args.id, args.phase)
    lines = _backtest_lines(args.id, args.phase, verdict, out, args.brief)
    if not args.brief:
        lines.append("Next: python -m qlab report " + args.id)
    lines.append(DISCLAIMER)
    emit(lines, args.brief)
    return EXIT_RUN_ERROR if verdict == "ERROR" else EXIT_OK


def cmd_report(args):
    lab, ctx = _ctx(args)
    out = ctx.get("pipeline").report(args.id)
    print(f"Report: {_rel(lab, out['report'])}" if args.brief else f"Report:    {out['report']}")
    print(f"Dashboard: {_rel(lab, out['dashboard'])}" if args.brief else f"Dashboard: {out['dashboard']}")
    if args.open:
        print(_open(out["report"], _rel(lab, out["report"]) if args.brief else None))
    return EXIT_OK


def cmd_dashboard(args):
    lab, ctx = _ctx(args)
    path = ctx.get("dashboard").write()
    print(f"Dashboard: {path}")
    if args.open:
        print(_open(str(path)))
    return EXIT_OK


def cmd_verify(args):
    lab = Lab(find_root(args.root))
    check = integrity.verify_lab(lab)
    print(json.dumps(check, indent=2) if args.json else
          ("OK: ledger chain, seals, tokens and results are intact" if check["ok"] else
           "TAMPERING / INCONSISTENCY DETECTED:\n  - " + "\n  - ".join(check["problems"])))
    if not args.json and not args.brief:
        print(f"seals={check['seals']} runs={check['runs']} attempts={check['attempts']} head={check['ledger_head'][:16]}")
    return EXIT_OK if check["ok"] else EXIT_INTEGRITY


def _audit(lab):
    """Write reports/audit.json and return the report dict (core, no plugins needed)."""
    s = summary.lab_summary(lab)
    chk = s["check"]
    rows = []
    for h in s["hypotheses"]:
        ins = h.get("insample") or {}
        rows.append({"id": h["id"], "attempt_no": h["attempt_no"], "raw_insample": ins.get("raw"),
                     "dsr_now": ins.get("dsr_now"), "holm": ins.get("holm"),
                     "corrected": h.get("corrected"), "holdout": (h.get("holdout") or {}).get("raw"),
                     "seal_hash": h["seal_hash"], "n_trials_now": ins.get("n_trials_now"),
                     "evaporation": ins.get("evaporation")})
    report = {"integrity_ok": chk["ok"], "problems": chk["problems"], "attempts": s["attempts"],
              "sealed_attempts": s.get("sealed_attempts"), "unsealed_attempts": s.get("unsealed_attempts"),
              "alpha": s["alpha"], "dsr_threshold": s["dsr_threshold"], "ledger_head": chk["ledger_head"],
              "hypotheses": rows}
    out = lab.reports_dir / "audit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(integrity.clean_nan(report), indent=2), encoding="utf-8")
    report["path"] = out
    return report


def _audit_row(r):
    dsr = "null" if r["dsr_now"] is None else f"{r['dsr_now']:.3f}"
    padj = (r["holm"] or {}).get("p_adj")
    padj = "null" if padj is None else f"{padj:.4f}"
    return f"  {r['id']:<28} raw={r['raw_insample']} DSR={dsr} Holm_p_adj={padj} corrected={r['corrected']} holdout={r['holdout']}"


def _audit_lines(rep, brief, only=None):
    lines = [f"AUDIT integrity: {'OK' if rep['integrity_ok'] else 'FAILED'}  attempts={rep['attempts']}"
             + ("" if brief else f"  ledger head={rep['ledger_head'][:16]}")]
    lines += [f"  problem: {p}" for p in rep["problems"]]
    rows = [r for r in rep["hypotheses"] if only is None or r["id"] == only]
    for r in rows:
        lines.append(_audit_row(r))
        if not brief and r.get("evaporation"):
            lines.append("    DSR vs N trials: " + " ".join(
                f"{p['n_trials']}:{'null' if p['dsr'] is None else format(p['dsr'], '.2f')}" for p in r["evaporation"]))
    if brief and only is not None and len(rep["hypotheses"]) > len(rows):
        lines.append(f"  ({len(rep['hypotheses']) - len(rows)} other hypotheses: python -m qlab audit --brief)")
    return lines


def cmd_audit(args):
    lab = Lab(find_root(args.root))
    rep = _audit(lab)
    lines = _audit_lines(rep, args.brief)
    lines.append(f"Audit file: {_rel(lab, rep['path']) if args.brief else rep['path']}")
    try:
        lab2, ctx = _ctx(args)
        dash = ctx.get("dashboard").write()
        lines.append(f"Dashboard: {_rel(lab, dash) if args.brief else dash}")
    except Exception as exc:  # dashboard plugin may be unmounted; the audit itself is core
        lines.append(f"(dashboard not written: {exc})")
    emit(lines, args.brief)
    return EXIT_OK if rep["integrity_ok"] else EXIT_INTEGRITY


def cmd_run(args):
    """One shot: seal (if needed) -> backtest -> report -> audit, compact output for one droid turn."""
    lab, ctx = _ctx(args)
    hid, phase, pipe = args.id, args.phase, ctx.get("pipeline")
    lines = []
    if lab.sealed_path(hid, phase).exists():
        lines.append(f"seal: already sealed ({phase}), not resealed")
    elif args.sealed_only:
        raise integrity.SealError(f"{hid} ({phase}) is not sealed and --sealed-only was given")
    else:
        if phase == "insample":
            require_confirmation(lab, ctx, hid, args.confirm)
        sealed = pipe.seal(hid, phase)
        lines.append(f"SEALED {hid} ({phase}) sha256={sealed['seal_hash'][:16]}.. attempt={sealed['attempt_no']}")
    verdict, out = _backtest(lab, ctx, hid, phase)
    lines += _backtest_lines(hid, phase, verdict, out, args.brief)
    rep = pipe.report(hid)
    lines.append(f"Report: {_rel(lab, rep['report'])}  Dashboard: {_rel(lab, rep['dashboard'])}")
    if args.open:
        lines.append(_open(rep["report"], _rel(lab, rep["report"])))
    au = _audit(lab)
    lines += _audit_lines(au, args.brief, only=hid)
    lines.append(DISCLAIMER)
    emit(lines, args.brief)
    if not au["integrity_ok"]:
        return EXIT_INTEGRITY
    return EXIT_RUN_ERROR if verdict == "ERROR" else EXIT_OK


def cmd_models(args):
    from qlab import models as mdl
    lab = Lab(find_root(args.root))
    cfg = mdl.settings(lab.config)
    profile = args.profile or cfg["profile"]
    plan = mdl.resolve(cfg, profile)
    droids_dir = lab.root / ".factory" / "droids"
    write = args.action == "apply" and not args.check and not args.dry_run
    rows = mdl.apply(droids_dir, plan, write=write)
    verb = "changed" if write else ("differs" if args.action == "show" else "would change")
    lines = [f"MODELS profile={profile} ({'written' if write else 'not written'})"]
    for r in rows:
        eff = f" reasoningEffort={r['reasoningEffort']}" if r.get("reasoningEffort") else ""
        st = {"changed": verb, "ok": "ok", "missing": "missing file"}[r["status"]]
        before = r.get("before") or {}
        was = "" if r["status"] != "changed" else f" (was {before.get('model')}" + (
            f"/{before.get('reasoningEffort')})" if before.get("reasoningEffort") else ")")
        lines.append(f"  {r['droid']:<11} model={r['model']}{eff}  {st}{was}")
    lines += ["  warning: " + w for w in mdl.warnings(plan)]
    emit(lines, args.brief)
    if args.check and any(r["status"] != "ok" for r in rows):
        return EXIT_INTEGRITY
    return EXIT_OK


def cmd_status(args):
    lab = Lab(find_root(args.root))
    s = summary.lab_summary(lab)
    sealed = {h["id"] for h in s["hypotheses"]}
    drafts = sorted(p.stem for p in lab.hypotheses_dir.glob("*.yaml")) if lab.hypotheses_dir.exists() else []
    b = args.brief
    lines = [f"Lab: {lab.root.name}  integrity={'OK' if s['check']['ok'] else 'PROBLEMS'}  attempts={s['attempts']}"]
    if not b:
        lines.append(f"Holdout boundary configured: {'yes' if lab.settings.get('holdout_start') else 'no'}")
    for d in drafts:
        if d not in sealed:
            lines.append(f"  draft    {d:<28} -> " + (f"python -m qlab run {d} --brief" if b else f"python -m qlab seal {d}"))
    for h in s["hypotheses"]:
        ins = h.get("insample")
        if b:
            nxt = f"python -m qlab run {h['id']} --brief" if not ins else "done"
        else:
            nxt = "python -m qlab backtest " + h["id"] if not ins else (
                "python -m qlab report " + h["id"] if not lab.report_path(h["id"]).exists() else "done")
        lines.append(f"  sealed   {h['id']:<28} corrected={h.get('corrected')}  next: {nxt}")
    rep = lab.reports_dir / "index.html"
    if rep.exists():
        lines.append(f"Dashboard: {_rel(lab, rep) if b else rep}")
    emit(lines, b)
    return EXIT_OK


def cmd_plugins(args):
    lab, ctx = _ctx(args)
    print("Mounted plugins: " + ", ".join(ctx.mounted))
    for kind in ("data", "calendar", "strategy", "metric", "gate"):
        print(f"  {kind:<9}: " + ", ".join(sorted(ctx.registry(kind))))
    eps = entry_points()
    print("Installed entry points (qlab.plugins): " + (", ".join(sorted(eps)) or "none"))
    missing = [g for g in REQUIRED_GATES if g not in ctx.registry("gate")]
    if missing:
        print("WARNING: required gates not mounted -> every run will be ERROR: " + ", ".join(missing))
    return EXIT_OK


def cmd_fetch(args):
    lab, ctx = _ctx(args)
    src = ctx.lookup("data", args.source)
    bars = src.load([args.symbol], args.timeframe, args.start, args.end, {})
    sym = args.symbol
    df = {f: bars.field(f)[sym] for f in ("open", "high", "low", "close", "volume")}
    import pandas as pd
    out = pd.DataFrame(df)
    out.index = out.index.strftime("%Y-%m-%d" if args.timeframe == "1d" else "%Y-%m-%dT%H:%M:%SZ")
    out.index.name = "timestamp"
    path = lab.resolve(args.out or f"data/{sym.replace('/', '')}_{args.timeframe}.csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(path, na_rep="")
    print(f"Wrote {len(out)} bars: {path}")
    return EXIT_OK


def cmd_paper(args):
    from qlab.core import paper as pcore
    lab, ctx = _ctx(args)
    for svc in ("paper_engine", "paper_feed"):
        if not ctx.has(svc):
            raise LookupError(f"paper trading needs plugin providing '{svc}' (paper.engine, paper.feed in lab.yaml)")
    eng = ctx.get("paper_engine")
    lines = ["SIMULATION ONLY - no broker, no keys, no real orders."]
    b = getattr(args, "brief", False)
    if args.action == "start":
        out = eng.start(args.id, exploratory=args.exploratory, replay_from=args.replay_from, capital=args.capital)
        lines.append(f"PAPER START {args.id}: session {out['session']}  label={out['label']}  mode={out['mode']}")
        lines.append(f"  locked to seal of {args.id}; first bar: "
                     f"{out['start_bar'] or 'the first complete bar after ' + str(out['after_bar'])}")
        emit(lines, b)
        return EXIT_OK
    ids = [args.id] if args.id else sorted({s["hypothesis_id"] for s in pcore.sessions(lab).values()
                                             if args.action != "step" or s["stop"] is None})
    if args.action == "step":
        for hid in ids:
            out = eng.step(hid, max_bars=args.bars, until=args.until)
            msg = ("no new bar (already up to date)" if out["skipped"]
                   else f"{len(out['new_bars'])} bar(s): {out['new_bars'][0][:10]} .. {out['new_bars'][-1][:10]}")
            lines.append(f"PAPER STEP {hid}: {msg}")
        if ctx.has("paper_reporter"):
            for hid in ids:
                path = ctx.get('paper_reporter').write(hid)
                if not b:
                    lines.append(f"  paper report: {path}")
            dash = ctx.get('dashboard').write()
            if not b:
                lines.append(f"Dashboard: {dash}")
        emit(lines, b)
        return EXIT_OK
    if args.action == "stop":
        out = eng.stop(args.id, args.reason or "")
        lines.append(f"PAPER STOP {args.id}: session {out['session']} closed")
        emit(lines, b)
        return EXIT_OK
    if args.action == "report":
        for hid in ids:
            path = ctx.get('paper_reporter').write(hid)
            lines.append(f"Paper report: {_rel(lab, path) if b else path}")
        dash = ctx.get('dashboard').write()
        lines.append(f"Dashboard: {_rel(lab, dash) if b else dash}")
        emit(lines, b)
        return EXIT_OK
    # status
    items = ctx.get("paper_reporter").summaries() if ctx.has("paper_reporter") else []
    if args.id:
        items = [i for i in items if i["hypothesis_id"] == args.id]
    if not items:
        lines.append("no paper sessions")
    for i in items:
        st = i["stats"]
        f = lambda k: "null" if st.get(k) is None else f"{st[k]:.4g}"
        lines.append(f"  {i['session']:<28} {i['label']:<11} {i['mode']:<6} {i['status']:<7} "
                     f"last={str(i['last_bar'])[:10]} bars={st.get('n_bars', 0)} ret={f('total_return')} "
                     f"sharpe={f('sharpe_so_far')} maxdd={f('max_drawdown')} TE={f('tracking_error')}")
    emit(lines, b)
    return EXIT_OK


def cmd_universe(args):
    """Data coverage of a draft or sealed hypothesis' universe (no performance, holdout clipped)."""
    import yaml
    from qlab.core import universe as uni
    lab, ctx = _ctx(args)
    try:
        spec = integrity.load_sealed(lab, args.id, "insample")[0]
    except integrity.IntegrityError:
        spec = integrity.normalise_spec(lab, integrity.read_draft(lab, args.id))
        errs = integrity.validate_spec(lab, ctx, spec, args.id)
        if errs:
            print("Universe/spec problems:\n  - " + "\n  - ".join(errs))
            return EXIT_USAGE
    if not uni.is_multi(spec):
        print("single-source universe: " + ", ".join(spec["universe"]["symbols"]))
        return EXIT_OK
    bars = integrity.load_bars_guarded(lab, ctx, spec, "insample")
    print(f"grid={bars.meta['policy']['grid']} bars={len(bars.index)} base={bars.meta['base_currency']}")
    for c in uni.coverage(bars):
        print(f"  {c['symbol']:<10} {c['asset_class']:<8} {c['currency']} {c['calendar']:<12} {c['first']} .. {c['last']} "
              f"missing={c['missing']} stale={c['stale']} member_days={c['member_days']}")
    for p in uni.survivorship_problems(bars):
        print("  SURVIVORSHIP: " + p)
    return EXIT_OK


def _brief(s):
    s.add_argument("--brief", action="store_true",
                   help=f"compact output (at most {BRIEF_CAP} chars) for agents; skills use it by default")
    return s


def build_parser(extra=None):
    p = argparse.ArgumentParser(prog="qlab", description="Pre-registered quant research lab")
    p.add_argument("--root", default=None, help="lab folder (default: nearest folder with lab.yaml)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("new", help="write a hypothesis draft")
    s.add_argument("id")
    s.add_argument("--title")
    s.add_argument("--statement")
    s.add_argument("--strategy")
    s.add_argument("--params", help="k=v,k=v")
    s.add_argument("--symbols", help="comma separated")
    s.add_argument("--source", default="csv")
    s.add_argument("--timeframe", default="1d")
    s.add_argument("--from", dest="from_file", help="start from an existing YAML, e.g. examples/btc-sma-50-200.yaml")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_new)

    for name, fn, hlp in (("seal", cmd_seal, "freeze a hypothesis (SHA-256 + ledger)"),
                          ("backtest", cmd_backtest, "run a sealed hypothesis once")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("id")
        s.add_argument("--phase", default="insample", choices=["insample", "holdout"])
        if name == "seal":
            s.add_argument("--confirm", default=None, help="token from `qlab show <id>`, after the user said yes")
        _brief(s)
        s.set_defaults(fn=fn)

    s = sub.add_parser("show", help="summary of a draft (costs explicit) and its confirmation token; writes nothing")
    s.add_argument("id")
    _brief(s)
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("run", help="one shot: seal (if needed) -> backtest -> report -> audit")
    s.add_argument("id")
    s.add_argument("--phase", default="insample", choices=["insample", "holdout"])
    s.add_argument("--sealed-only", dest="sealed_only", action="store_true",
                   help="refuse instead of sealing an unsealed draft")
    s.add_argument("--confirm", default=None, help="token from `qlab show <id>`; required when run has to seal")
    s.add_argument("--open", action="store_true", help="open the HTML report in the browser")
    _brief(s)
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("models", help="route droids to models from lab.yaml models: profiles")
    s.add_argument("action", choices=["show", "apply"])
    s.add_argument("--profile", default=None, help="budget | balanced | quality | inherit | your own")
    s.add_argument("--check", action="store_true", help="apply: exit 1 if any droid differs, write nothing")
    s.add_argument("--dry-run", dest="dry_run", action="store_true", help="apply: show changes, write nothing")
    _brief(s)
    s.set_defaults(fn=cmd_models)

    s = sub.add_parser("report", help="write reports/<id>/report.html and the dashboard")
    s.add_argument("id")
    s.add_argument("--open", action="store_true")
    _brief(s)
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("dashboard", help="write reports/index.html")
    s.add_argument("--open", action="store_true")
    s.set_defaults(fn=cmd_dashboard)

    s = sub.add_parser("verify", help="tamper check of ledger, seals and results")
    s.add_argument("--json", action="store_true")
    _brief(s)
    s.set_defaults(fn=cmd_verify)

    _brief(sub.add_parser("audit", help="integrity + attempt-aware corrected verdicts")).set_defaults(fn=cmd_audit)
    _brief(sub.add_parser("status", help="what is drafted, sealed, run")).set_defaults(fn=cmd_status)
    sub.add_parser("plugins", help="list mounted plugins and registries").set_defaults(fn=cmd_plugins)

    s = sub.add_parser("universe", help="data coverage of a hypothesis universe (no performance)")
    s.add_argument("id")
    s.set_defaults(fn=cmd_universe)

    s = sub.add_parser("paper", help="paper trading simulation: start | step | status | stop | report")
    s.add_argument("action", choices=["start", "step", "status", "stop", "report"])
    s.add_argument("id", nargs="?", default=None, help="hypothesis id (step/status/report: all sessions if omitted)")
    s.add_argument("--exploratory", action="store_true", help="allow a sealed non-PASS hypothesis, labelled exploratory")
    s.add_argument("--replay-from", dest="replay_from", default=None,
                   help="simulate over stored bars from this date (only inside an opened holdout window)")
    s.add_argument("--capital", type=float, default=1_000_000, help="nominal capital (display only)")
    s.add_argument("--bars", type=int, default=None, help="max bars to process in this step")
    s.add_argument("--until", default=None, help="process bars up to this date")
    s.add_argument("--reason", default=None)
    _brief(s)
    s.set_defaults(fn=cmd_paper)

    s = sub.add_parser("fetch", help="download OHLCV to a CSV through a data plugin")
    s.add_argument("--source", default="binance_public")
    s.add_argument("--symbol", default="BTCUSDT")
    s.add_argument("--timeframe", default="1d")
    s.add_argument("--start", default=None)
    s.add_argument("--end", default=None)
    s.add_argument("--out", default=None)
    s.set_defaults(fn=cmd_fetch)
    # Commands added by mounted plugins: ctx.register("cli", name, obj with help, add_arguments(parser), run(args)).
    for name, c in sorted((extra or {}).items()):
        if name in sub.choices:
            continue  # built-in commands cannot be replaced by a plugin
        s = sub.add_parser(name, help=getattr(c, "help", None))
        c.add_arguments(s)
        s.set_defaults(fn=c.run)
    return p


def _plugin_commands(argv):
    """CLI commands registered by mounted plugins, loaded only when argv names a non built-in command."""
    root, cmd, i = None, None, 0
    while i < len(argv):
        a = argv[i]
        if a == "--root" and i + 1 < len(argv):
            root, i = argv[i + 1], i + 2
            continue
        if a.startswith("--root="):
            root = a.split("=", 1)[1]
        elif not a.startswith("-"):
            cmd = a
            break
        i += 1
    if cmd is None or cmd in BUILTIN_COMMANDS:
        return {}
    try:
        lab = Lab(find_root(root))
        return build_context(lab).registry("cli")
    except Exception as exc:  # unknown command after all: argparse reports it
        print(f"(plugin commands not loaded: {exc})", file=sys.stderr)
        return {}


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles may not be UTF-8
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser(_plugin_commands(argv)).parse_args(argv)
    try:
        return args.fn(args)
    except (integrity.SealError, integrity.RerunError, integrity.HoldoutError) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return EXIT_INTEGRITY
    except _paper_error() as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return EXIT_INTEGRITY
    except integrity.IntegrityError as exc:
        print(f"INTEGRITY ERROR: {exc}", file=sys.stderr)
        return EXIT_INTEGRITY
    except _models_error() as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (LabError, FileNotFoundError, FileExistsError, ValueError, LookupError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE


def _models_error():
    from qlab.models import ModelsError
    return ModelsError


def _paper_error():
    from qlab.core.paper import PaperError
    return PaperError


BUILTIN_COMMANDS = frozenset(next(a for a in build_parser()._actions
                                   if isinstance(a, argparse._SubParsersAction)).choices)

if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
