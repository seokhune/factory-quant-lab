"""Multi-asset universes: spec parsing, validation, point-in-time membership, guarded loading.

A v2 universe lists ``assets`` (each with its own data source and metadata) instead of a
single ``source`` + ``symbols``. The v1 form is still accepted and runs on the v1 path.

```yaml
universe:
  timeframe: 1d
  base_currency: USD
  calendar_policy: {grid: business_days, max_stale_bars: 5, boundary_ffill_limit: 0}
  assets:
    - {symbol: SPY, source: csv, asset_class: etf, currency: USD, calendar: nyse,
       options: {path: data/sample/SPY_1d.csv}}
  fx:                      # local -> base rates, only needed for non-base quote currencies
    EUR: {symbol: EURUSD=X, source: csv, calendar: fx_24_5, options: {path: ...}, invert: false}
  survivorship:            # exactly one of:
    membership: data/universes/my_universe.csv     # symbol,start,end (point in time)
    # static: "why a fixed list is not chosen with hindsight"
```

Survivorship rule: weights on a date where an asset is not a member are forced to 0 by the
engine, and an asset whose data stops before its membership ends makes the run ERROR
(gate ``universe_pit``), because silently dropping a delisted name is survivorship bias.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from . import align
from .types import FIELDS, Asset, Bars

ASSET_CLASSES = ("equity", "etf", "index", "fx", "crypto", "futures", "bond", "commodity", "cash")
DEFAULT_CALENDAR = {"equity": "nyse", "etf": "nyse", "index": "nyse", "bond": "nyse",
                    "commodity": "nyse", "futures": "weekdays", "fx": "fx_24_5",
                    "crypto": "crypto_24_7", "cash": "weekdays"}


def is_multi(spec_or_universe: dict) -> bool:
    u = spec_or_universe.get("universe", spec_or_universe)
    return isinstance(u, dict) and "assets" in u


def parse_assets(u: dict) -> List[Asset]:
    out = []
    for a in u.get("assets") or []:
        ac = a.get("asset_class", "equity")
        out.append(Asset(symbol=str(a["symbol"]), source=a.get("source", "csv"), asset_class=ac,
                         currency=a.get("currency", u.get("base_currency", "USD")),
                         calendar=a.get("calendar", DEFAULT_CALENDAR.get(ac, "weekdays")),
                         multiplier=float(a.get("multiplier", 1.0)),
                         options=dict(a.get("options") or {})))
    return out


def validate_universe(u: dict, ctx=None, lab=None) -> List[str]:
    errs = []
    assets = u.get("assets")
    if not isinstance(assets, list) or not assets:
        return ["universe.assets must be a non-empty list"]
    if "timeframe" not in u:
        errs.append("universe.timeframe is required")
    elif u["timeframe"] != "1d":
        errs.append("multi-asset universes currently support timeframe 1d only")
    base = u.get("base_currency")
    if not base:
        errs.append("universe.base_currency is required (e.g. USD)")
    seen = set()
    fx = u.get("fx") or {}
    for i, a in enumerate(assets):
        if not isinstance(a, dict) or "symbol" not in a:
            errs.append(f"universe.assets[{i}] needs a symbol")
            continue
        s = a["symbol"]
        if s in seen:
            errs.append(f"duplicate asset {s}")
        seen.add(s)
        for k in ("source", "asset_class", "currency"):
            if k not in a:
                errs.append(f"asset {s}: '{k}' is required (metadata is sealed explicitly)")
        if a.get("asset_class") and a["asset_class"] not in ASSET_CLASSES:
            errs.append(f"asset {s}: unknown asset_class '{a['asset_class']}' ({', '.join(ASSET_CLASSES)})")
        if ctx is not None and a.get("source") and a["source"] not in ctx.registry("data"):
            errs.append(f"asset {s}: unknown data source '{a['source']}'")
        cal = a.get("calendar", DEFAULT_CALENDAR.get(a.get("asset_class"), "weekdays"))
        if ctx is not None and cal not in ctx.registry("calendar"):
            errs.append(f"asset {s}: unknown calendar '{cal}' (mount calendar.builtin)")
        try:
            if float(a.get("multiplier", 1.0)) <= 0:
                errs.append(f"asset {s}: multiplier must be > 0")
        except (TypeError, ValueError):
            errs.append(f"asset {s}: multiplier must be a number")
        ccy = a.get("currency")
        if base and ccy and ccy != base and ccy not in fx:
            errs.append(f"asset {s}: quote currency {ccy} != base {base} and no universe.fx.{ccy} rate")
    for ccy, f in fx.items():
        if not isinstance(f, dict) or "symbol" not in f or "source" not in f:
            errs.append(f"universe.fx.{ccy} needs symbol and source")
    pol = u.get("calendar_policy") or {}
    unknown = set(pol) - set(align.DEFAULT_POLICY)
    if unknown:
        errs.append(f"unknown calendar_policy keys: {sorted(unknown)}")
    surv = u.get("survivorship") or {}
    if not (bool(surv.get("membership")) ^ bool(surv.get("static"))):
        errs.append("universe.survivorship needs exactly one of: membership (point-in-time file) "
                    "or static (a sentence on why the fixed list is not chosen with hindsight)")
    if surv.get("membership") and lab is not None:
        try:
            m = load_membership(lab.resolve(surv["membership"]))
            extra = set(m["symbol"]) - seen
            if extra:
                errs.append(f"membership file lists symbols not in universe.assets: {sorted(extra)}")
        except Exception as exc:
            errs.append(f"membership file: {exc}")
    return errs


def load_membership(path) -> pd.DataFrame:
    """symbol,start,end CSV (end empty = still a member). Several rows per symbol allowed."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    need = {"symbol", "start", "end"}
    if not need <= set(df.columns):
        raise ValueError(f"membership file needs columns {sorted(need)}")
    df["start"] = pd.to_datetime(df["start"])
    df["end"] = pd.to_datetime(df["end"].replace("", None))
    if (df["end"].notna() & (df["end"] < df["start"])).any():
        raise ValueError("membership end before start")
    return df


def membership_mask(membership: Optional[pd.DataFrame], grid: pd.DatetimeIndex,
                    symbols: List[str]) -> pd.DataFrame:
    if membership is None:
        return pd.DataFrame(True, index=grid, columns=symbols)
    m = pd.DataFrame(False, index=grid, columns=symbols)
    for _, row in membership.iterrows():
        if row["symbol"] not in m.columns:
            continue
        end = row["end"] if pd.notna(row["end"]) else grid.max() if len(grid) else row["start"]
        m.loc[(grid >= row["start"]) & (grid <= end), row["symbol"]] = True
    return m


def _source_frame(ctx, asset_like: dict, symbol: str, timeframe: str, end_arg) -> pd.DataFrame:
    src = ctx.lookup("data", asset_like["source"])
    bars = src.load([symbol], timeframe, None, end_arg, dict(asset_like.get("options") or {}))
    return pd.DataFrame({f: bars.field(f)[symbol] for f in FIELDS})


def build_panel(ctx, u: dict, end: Optional[pd.Timestamp], holdout_cut: Optional[pd.Timestamp],
                boundaries=(), raw: Optional[Dict[str, pd.DataFrame]] = None) -> Bars:
    """Load every asset (clipped BEFORE alignment), align on the grid, convert FX, add masks."""
    assets = parse_assets(u)
    policy = align.policy_with_defaults(u.get("calendar_policy"))
    base = u.get("base_currency", "USD")
    cals = ctx.registry("calendar") if ctx is not None else {}
    end_arg = None if end is None else str(end.date())

    def clip(df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df.index = align.to_dates(df.index)
        if holdout_cut is not None:
            df = df[df.index < holdout_cut.tz_localize(None).normalize()]
        if end is not None:
            df = df[df.index <= end.tz_localize(None).normalize()]
        return df

    frames_raw = {}
    for a in assets:
        if raw is not None and a.symbol in raw:
            frames_raw[a.symbol] = clip(raw[a.symbol])
        else:
            frames_raw[a.symbol] = clip(_source_frame(ctx, {"source": a.source, "options": a.options},
                                                      a.symbol, u.get("timeframe", "1d"), end_arg))
    fx_raw = {}
    for ccy, f in (u.get("fx") or {}).items():
        key = f"fx:{ccy}"
        df = raw[key] if raw is not None and key in raw else _source_frame(ctx, f, f["symbol"], "1d", end_arg)
        fx_raw[ccy] = clip(df)

    starts = [df.index.min() for df in frames_raw.values() if len(df)]
    stops = [df.index.max() for df in frames_raw.values() if len(df)]
    if not starts:
        raise ValueError("no data for any asset in the universe")
    grid = align.make_grid(policy, min(starts), max(stops), cals,
                           [df.index for df in frames_raw.values()])
    syms = [a.symbol for a in assets]
    fields = {f: pd.DataFrame(index=grid, columns=syms, dtype=float) for f in FIELDS}
    masks = {k: pd.DataFrame(False, index=grid, columns=syms) for k in ("stale", "missing", "session")}
    kw = dict(max_stale_bars=int(policy["max_stale_bars"]), boundaries=boundaries,
              boundary_ffill_limit=int(policy["boundary_ffill_limit"]))
    for a in assets:
        df = frames_raw[a.symbol]
        cal = cals.get(a.calendar)
        sessions = cal.sessions(grid.min(), grid.max()) if cal is not None and len(grid) else None
        close, stale, missing, session = align.asof_align(df["close"], grid, sessions, **kw)
        fields["close"][a.symbol] = close
        for f in ("open", "high", "low"):
            v, _, _, _ = align.asof_align(df[f], grid, sessions, **kw)
            fields[f][a.symbol] = v.where(~stale, close)   # closed day = flat bar at last close
        vol, _, _, _ = align.asof_align(df["volume"], grid, sessions, **kw)
        fields["volume"][a.symbol] = vol.where(~stale)     # no trading on a closed day: NaN, not 0
        masks["stale"][a.symbol], masks["missing"][a.symbol] = stale, missing
        masks["session"][a.symbol] = session & ~stale
    rates = {}
    for ccy, f in (u.get("fx") or {}).items():
        cal = cals.get(f.get("calendar", "fx_24_5"))
        sessions = cal.sessions(grid.min(), grid.max()) if cal is not None else None
        r, _, _, _ = align.asof_align(fx_raw[ccy]["close"], grid, sessions, **kw)
        rates[ccy] = align.fx_rate_series(r, bool(f.get("invert", False)))
    ccys = {a.symbol: a.currency for a in assets}
    lag = int(policy.get("fx_lag_bars", 0))
    for f in ("open", "high", "low", "close"):
        fields[f] = align.convert_to_base(fields[f], ccys, base, rates, lag)
    surv = u.get("survivorship") or {}
    membership = None
    if surv.get("membership") and ctx is not None and getattr(ctx, "lab", None) is not None:
        membership = load_membership(ctx.lab.resolve(surv["membership"]))
    elif isinstance(surv.get("membership_frame"), pd.DataFrame):
        membership = surv["membership_frame"]
    masks["member"] = membership_mask(membership, grid, syms)
    utc = grid.tz_localize("UTC")
    for d in (fields, masks):
        for k in d:
            d[k].index = utc
    meta = {"assets": {a.symbol: a for a in assets}, "base_currency": base, "policy": policy,
            "masks": masks, "fx_rates": {k: v.set_axis(utc) for k, v in rates.items()},
            "membership": membership}
    return Bars(fields, u.get("timeframe", "1d"), align.grid_periods_per_year(policy), meta)


def coverage(bars: Bars) -> List[dict]:
    """Per-asset data coverage (no performance): first/last bar, missing and stale counts."""
    out = []
    for s, a in bars.assets.items():
        c = bars.close[s]
        valid = c.dropna()
        out.append({"symbol": s, "asset_class": a.asset_class, "currency": a.currency,
                    "calendar": a.calendar,
                    "first": str(valid.index[0].date()) if len(valid) else None,
                    "last": str(valid.index[-1].date()) if len(valid) else None,
                    "missing": int(bars.mask("missing")[s].sum()),
                    "stale": int(bars.mask("stale")[s].sum()),
                    "member_days": int(bars.mask("member")[s].sum())})
    return out


def survivorship_problems(bars: Bars) -> List[str]:
    """An asset that is a member on a date but has no price (data ended early) = survivorship risk."""
    probs = []
    member = bars.mask("member")
    if member is None:
        return probs
    for s in bars.symbols:
        c = bars.close[s]
        valid = c.dropna()
        if not len(valid):
            if member[s].any():
                probs.append(f"{s}: member but no data at all")
            continue
        after = member[s] & (c.index > valid.index[-1])
        if after.any():
            probs.append(f"{s}: data ends {valid.index[-1].date()} but membership continues to "
                         f"{c.index[after][-1].date()} (delisting dropped = survivorship bias)")
    return probs


def asset_class_of(bars: Bars) -> Dict[str, str]:
    return {s: a.asset_class for s, a in bars.assets.items()}


def investable(bars: Bars) -> pd.DataFrame:
    """Boolean mask: member AND has a known price on that row (point in time)."""
    m = bars.mask("member")
    has = bars.close.notna()
    return has if m is None else (has & m.reindex_like(has).fillna(False).astype(bool))
