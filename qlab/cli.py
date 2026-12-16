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
from qlab.core.lab import REQUIRED_GATES, Lab, LabError, find_root, required_gates_for
from qlab.core.loader import build_context, entry_points

EXIT_OK, EXIT_INTEGRITY, EXIT_USAGE, EXIT_RUN_ERROR = 0, 1, 2, 3


def _ctx(args):
    lab = Lab(find_root(args.root))
    return lab, build_context(lab)


def _open(path: str) -> None:
    try:
        webbrowser.open(Path(path).resolve().as_uri())
    except Exception:
        pass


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
    print(f"Draft written: {path}")
    print("Edit it if needed, then seal it BEFORE looking at any result:  python -m qlab seal " + args.id)
    return EXIT_OK


def cmd_seal(args):
    lab, ctx = _ctx(args)
    out = ctx.get("pipeline").seal(args.id, args.phase)
    print(f"SEALED {args.id} ({args.phase})")
    print(f"  sha256     : {out['seal_hash']}")
    print(f"  attempt no : {out['attempt_no']} (lab-wide count used for the Deflated Sharpe Ratio)")
    print(f"  sealed file: {out['path']}")
    print("Sealed files are immutable. Any change = a new hypothesis id = another attempt.")
    return EXIT_OK


def cmd_backtest(args):
    lab, ctx = _ctx(args)
    out = ctx.get("pipeline").run(args.id, args.phase)
    # Core re-check, independent of which pipeline/gates are mounted.
    check = integrity.verify_lab(lab)
    ev = integrity.Ledger(lab.ledger_path).find("run", args.id, args.phase)
    verdict = out["verdict"]
    try:
        required = required_gates_for(integrity.load_sealed(lab, args.id, args.phase)[0])
    except integrity.IntegrityError:
        required = REQUIRED_GATES
    if not ev or not set(required) <= set(ev[0]["payload"].get("gates_seen") or []) or not check["ok"]:
        verdict = "ERROR"
    print(f"VERDICT {args.id} ({args.phase}): {verdict}   (decided by Python from sealed criteria)")
    for g in out["gates"]:
        print(f"  gate {g['gate']:<20} {g['status']:<5} {g['detail']}")
    for c in out["criteria"]:
        print(f"  criterion {c['metric']} {c['op']} {c['value']}: {c['status']} ({c['detail']})")
    m = out["metrics"]
    keys = [k for k in ("sharpe", "cagr", "max_drawdown", "n_trades", "dsr", "n_trials") if k in m]
    print("  " + "  ".join(f"{k}={m[k]:.4g}" if isinstance(m[k], float) else f"{k}={m[k]}" for k in keys))
    print(f"Result: {out['result_path']}")
    print("Next: python -m qlab report " + args.id)
    print("Backtest results are not proof of future performance and not investment advice.")
    return EXIT_RUN_ERROR if verdict == "ERROR" else EXIT_OK


def cmd_report(args):
    lab, ctx = _ctx(args)
    out = ctx.get("pipeline").report(args.id)
    print(f"Report:    {out['report']}")
    print(f"Dashboard: {out['dashboard']}")
    if args.open:
        _open(out["report"])
    return EXIT_OK


def cmd_dashboard(args):
    lab, ctx = _ctx(args)
    path = ctx.get("dashboard").write()
    print(f"Dashboard: {path}")
    if args.open:
        _open(str(path))
    return EXIT_OK


def cmd_verify(args):
    lab = Lab(find_root(args.root))
    check = integrity.verify_lab(lab)
    print(json.dumps(check, indent=2) if args.json else
          ("OK: ledger chain, seals, tokens and results are intact" if check["ok"] else
           "TAMPERING / INCONSISTENCY DETECTED:\n  - " + "\n  - ".join(check["problems"])))
    if not args.json:
        print(f"seals={check['seals']} runs={check['runs']} attempts={check['attempts']} head={check['ledger_head'][:16]}")
    return EXIT_OK if check["ok"] else EXIT_INTEGRITY


def cmd_audit(args):
    lab = Lab(find_root(args.root))
    s = summary.lab_summary(lab)
    chk = s["check"]
    rows = []
    for h in s["hypotheses"]:
        ins = h.get("insample") or {}
        rows.append({"id": h["id"], "attempt_no": h["attempt_no"], "raw_insample": ins.get("raw"),
                     "dsr_now": ins.get("dsr_now"), "holm": ins.get("holm"),
                     "corrected": h.get("corrected"), "holdout": (h.get("holdout") or {}).get("raw"),
                     "seal_hash": h["seal_hash"]})
    report = {"integrity_ok": chk["ok"], "problems": chk["problems"], "attempts": s["attempts"],
              "alpha": s["alpha"], "dsr_threshold": s["dsr_threshold"], "ledger_head": chk["ledger_head"],
              "hypotheses": rows}
    out = lab.reports_dir / "audit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(integrity.clean_nan(report), indent=2), encoding="utf-8")
    print(f"AUDIT integrity: {'OK' if chk['ok'] else 'FAILED'}  attempts={s['attempts']}  ledger head={chk['ledger_head'][:16]}")
    for p in chk["problems"]:
        print(f"  problem: {p}")
    for r in rows:
        dsr = "null" if r["dsr_now"] is None else f"{r['dsr_now']:.3f}"
        padj = (r["holm"] or {}).get("p_adj")
        padj = "null" if padj is None else f"{padj:.4f}"
        print(f"  {r['id']:<28} raw={r['raw_insample']} DSR={dsr} Holm_p_adj={padj} corrected={r['corrected']} holdout={r['holdout']}")
    print(f"Audit file: {out}")
    try:
        lab2, ctx = _ctx(args)
        print(f"Dashboard: {ctx.get('dashboard').write()}")
    except Exception as exc:  # dashboard plugin may be unmounted; the audit itself is core
        print(f"(dashboard not written: {exc})")
    return EXIT_OK if chk["ok"] else EXIT_INTEGRITY


def cmd_status(args):
    lab = Lab(find_root(args.root))
    s = summary.lab_summary(lab)
    sealed = {h["id"] for h in s["hypotheses"]}
    drafts = sorted(p.stem for p in lab.hypotheses_dir.glob("*.yaml")) if lab.hypotheses_dir.exists() else []
    print(f"Lab: {lab.root.name}  integrity={'OK' if s['check']['ok'] else 'PROBLEMS'}  attempts={s['attempts']}")
    print(f"Holdout boundary configured: {'yes' if lab.settings.get('holdout_start') else 'no'}")
    for d in drafts:
        if d not in sealed:
            print(f"  draft    {d:<28} -> python -m qlab seal {d}")
    for h in s["hypotheses"]:
        ins = h.get("insample")
        nxt = "python -m qlab backtest " + h["id"] if not ins else (
            "python -m qlab report " + h["id"] if not lab.report_path(h["id"]).exists() else "done")
        print(f"  sealed   {h['id']:<28} corrected={h.get('corrected')}  next: {nxt}")
    rep = lab.reports_dir / "index.html"
    if rep.exists():
        print(f"Dashboard: {rep}")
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
    print("SIMULATION ONLY - no broker, no keys, no real orders.")
    if args.action == "start":
        out = eng.start(args.id, exploratory=args.exploratory, replay_from=args.replay_from, capital=args.capital)
        print(f"PAPER START {args.id}: session {out['session']}  label={out['label']}  mode={out['mode']}")
        print(f"  locked to seal of {args.id}; first bar: "
              f"{out['start_bar'] or 'the first complete bar after ' + str(out['after_bar'])}")
        return EXIT_OK
    ids = [args.id] if args.id else sorted({s["hypothesis_id"] for s in pcore.sessions(lab).values()
                                             if args.action != "step" or s["stop"] is None})
    if args.action == "step":
        for hid in ids:
            out = eng.step(hid, max_bars=args.bars, until=args.until)
            msg = ("no new bar (already up to date)" if out["skipped"]
                   else f"{len(out['new_bars'])} bar(s): {out['new_bars'][0][:10]} .. {out['new_bars'][-1][:10]}")
            print(f"PAPER STEP {hid}: {msg}")
        if ctx.has("paper_reporter"):
            for hid in ids:
                print(f"  paper report: {ctx.get('paper_reporter').write(hid)}")
            print(f"Dashboard: {ctx.get('dashboard').write()}")
        return EXIT_OK
    if args.action == "stop":
        out = eng.stop(args.id, args.reason or "")
        print(f"PAPER STOP {args.id}: session {out['session']} closed")
        return EXIT_OK
    if args.action == "report":
        for hid in ids:
            print(f"Paper report: {ctx.get('paper_reporter').write(hid)}")
        print(f"Dashboard: {ctx.get('dashboard').write()}")
        return EXIT_OK
    # status
    items = ctx.get("paper_reporter").summaries() if ctx.has("paper_reporter") else []
    if args.id:
        items = [i for i in items if i["hypothesis_id"] == args.id]
    if not items:
        print("no paper sessions")
    for i in items:
        st = i["stats"]
        f = lambda k: "null" if st.get(k) is None else f"{st[k]:.4g}"
        print(f"  {i['session']:<28} {i['label']:<11} {i['mode']:<6} {i['status']:<7} last={str(i['last_bar'])[:10]} "
              f"bars={st.get('n_bars', 0)} ret={f('total_return')} sharpe={f('sharpe_so_far')} "
              f"maxdd={f('max_drawdown')} TE={f('tracking_error')}")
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


def build_parser():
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
        s.set_defaults(fn=fn)

    s = sub.add_parser("report", help="write reports/<id>/report.html and the dashboard")
    s.add_argument("id")
    s.add_argument("--open", action="store_true")
    s.set_defaults(fn=cmd_report)

    s = sub.add_parser("dashboard", help="write reports/index.html")
    s.add_argument("--open", action="store_true")
    s.set_defaults(fn=cmd_dashboard)

    s = sub.add_parser("verify", help="tamper check of ledger, seals and results")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_verify)

    sub.add_parser("audit", help="integrity + attempt-aware corrected verdicts").set_defaults(fn=cmd_audit)
    sub.add_parser("status", help="what is drafted, sealed, run").set_defaults(fn=cmd_status)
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
    s.set_defaults(fn=cmd_paper)

    s = sub.add_parser("fetch", help="download OHLCV to a CSV through a data plugin")
    s.add_argument("--source", default="binance_public")
    s.add_argument("--symbol", default="BTCUSDT")
    s.add_argument("--timeframe", default="1d")
    s.add_argument("--start", default=None)
    s.add_argument("--end", default=None)
    s.add_argument("--out", default=None)
    s.set_defaults(fn=cmd_fetch)
    return p


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles may not be UTF-8
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    args = build_parser().parse_args(argv)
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
    except (LabError, FileNotFoundError, FileExistsError, ValueError, LookupError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE


def _paper_error():
    from qlab.core.paper import PaperError
    return PaperError


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
