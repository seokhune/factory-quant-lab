"""gate.universe_pit - point-in-time universe / survivorship check (required for multi-asset).

ERROR when an asset is a member on a date but its data has already ended (a delisting was
dropped), when a strategy put weight on a non-member, or when no membership rule was sealed.
The engine also forces non-member weights to 0, so this gate reports rather than repairs.

Optional listing ledger (``config: {gate.universe_pit: {listing_ledger: <csv>}}``, built by
``python -m qlab.plugins.data_binance_vision ledger``): every asset loaded from the
``binance_vision`` source must appear in the ledger, and its membership may not start before
the symbol's first archive month or continue after its delisting day. A configured ledger that
cannot be read is an ERROR, never a skip.
"""
from qlab.core import universe as uni
from qlab.core.types import ERROR, PASS, Gate, GateResult

LEDGER_SOURCES = ("binance_vision",)


def listing_problems(bars, spec, ledger) -> list:
    """Membership outside the symbol's listed window, per the delisted-inclusive ledger."""
    from qlab.plugins.data_binance_vision import listing_window
    probs = []
    member = bars.mask("member")
    if member is None:
        return probs
    for a in spec["universe"].get("assets") or []:
        if a.get("source") not in LEDGER_SOURCES:
            continue
        sym = str(a["symbol"])
        market = (a.get("options") or {}).get("market", "um")
        row = ledger[(ledger["market"] == market) & (ledger["symbol"] == sym.replace("/", "").upper())]
        if not len(row):
            probs.append(f"{sym}: not in the {market} listing ledger")
            continue
        first, last = listing_window(row.iloc[0])
        if sym not in member.columns:
            continue
        days = member.index[member[sym].to_numpy(bool)].tz_localize(None).normalize()
        if not len(days):
            continue
        if days.min() < first:
            probs.append(f"{sym}: member from {days.min().date()} but first listed {first.date()} (pre-listing)")
        if last is not None and days.max() > last:
            probs.append(f"{sym}: member until {days.max().date()} but delisted {last.date()}")
    return probs


class UniversePitGate(Gate):
    name = "universe_pit"

    def __init__(self, config=None):
        self.config = config or {}

    def after_run(self, ctx, run, result):
        if not uni.is_multi(run.spec):
            return None
        bars = run.artifacts.get("bars")
        if bars is None:
            return GateResult(self.name, ERROR, "no aligned universe was loaded")
        surv = run.spec["universe"].get("survivorship") or {}
        if not (surv.get("membership") or surv.get("static")):
            return GateResult(self.name, ERROR, "no survivorship rule sealed")
        probs = uni.survivorship_problems(bars)
        off = run.artifacts.get("nonmember_weight_rows", 0)
        if off:
            probs.append(f"strategy proposed weight for non-members on {off} rows (forced to 0 by the engine)")
        ledger_path = self.config.get("listing_ledger")
        if ledger_path:
            try:
                from qlab.plugins.data_binance_vision import load_ledger
                ledger = load_ledger(run.lab.resolve(ledger_path) if run.lab is not None else ledger_path)
                probs.extend(listing_problems(bars, run.spec, ledger))
            except Exception as exc:  # a configured ledger that cannot be used fails closed
                probs.append(f"listing ledger {ledger_path}: {type(exc).__name__}: {exc}")
        cov = uni.coverage(bars)
        data = {"coverage": cov, "rule": "membership" if surv.get("membership") else "static"}
        if ledger_path:
            data["listing_ledger"] = str(ledger_path)
        if probs:
            return GateResult(self.name, ERROR, "; ".join(probs), data)
        kind = f"membership file {surv['membership']}" if surv.get("membership") else "static list (reason sealed)"
        extra = ", listing ledger checked" if ledger_path else ""
        return GateResult(self.name, PASS, f"{len(cov)} assets, {kind}, no data ends inside membership{extra}", data)


def apply(ctx, config):
    ctx.register("gate", "universe_pit", UniversePitGate(config))
