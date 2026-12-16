"""Interfaces shared by plugins. Multi-asset / multi-timeframe.

* ``Bars``        – aligned OHLCV panel: one DataFrame per field, columns = symbols.
                    ``bars.meta`` carries multi-asset metadata (asset classes, currencies,
                    calendars) and point-in-time masks (``session``, ``stale``, ``member``).
* ``Asset``       – per-asset metadata from a hypothesis universe.
* ``DataSource``  – base class for data plugins (CSV, ccxt, yfinance, ...).
* ``Gate``        – base class for validation gates.
* ``GateResult``  – PASS / FAIL / ERROR with a human-readable detail.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import pandas as pd

PASS, FAIL, ERROR = "PASS", "FAIL", "ERROR"
FIELDS = ("open", "high", "low", "close", "volume")


MASKS = ("session", "stale", "member", "missing")


@dataclass
class Asset:
    """Metadata of one instrument in a multi-asset universe."""

    symbol: str
    source: str
    asset_class: str = "equity"       # equity | etf | index | fx | crypto | futures | bond | commodity
    currency: str = "USD"             # quote currency of the price series
    calendar: str = "weekdays"        # trading calendar name (registry "calendar")
    multiplier: float = 1.0           # contract multiplier (futures); 1 for cash instruments
    options: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"symbol": self.symbol, "source": self.source, "asset_class": self.asset_class,
                "currency": self.currency, "calendar": self.calendar, "multiplier": self.multiplier}


class Bars:
    """Aligned OHLCV panel. Missing values stay NaN; nothing is silently forward-filled.

    ``meta`` (optional, multi-asset) holds ``assets`` (symbol -> Asset), ``base_currency``,
    ``policy`` and boolean DataFrames in ``meta["masks"]``:
    ``session`` (venue open that day), ``stale`` (value carried from an earlier session),
    ``member`` (point-in-time universe membership) and ``missing`` (expected bar absent).
    """

    def __init__(self, frames: Dict[str, pd.DataFrame], timeframe: str = "1d",
                 periods_per_year: int = 365, meta: Optional[dict] = None) -> None:
        self.frames = frames  # field -> DataFrame(index=time, columns=symbols)
        self.timeframe = timeframe
        self.periods_per_year = periods_per_year
        self.meta = meta or {}

    def _meta_rows(self, pick) -> dict:
        if not self.meta:
            return {}
        out = dict(self.meta)
        out["masks"] = {k: pick(v) for k, v in (self.meta.get("masks") or {}).items()}
        return out

    def mask(self, name: str) -> Optional[pd.DataFrame]:
        return (self.meta.get("masks") or {}).get(name)

    @property
    def assets(self) -> Dict[str, "Asset"]:
        return self.meta.get("assets") or {}

    @property
    def is_multi(self) -> bool:
        return bool(self.meta.get("assets"))

    @classmethod
    def from_symbol_frames(cls, per_symbol: Dict[str, pd.DataFrame], timeframe: str = "1d",
                           periods_per_year: int = 365) -> "Bars":
        index = None
        for df in per_symbol.values():
            index = df.index if index is None else index.union(df.index)
        frames = {}
        for f in FIELDS:
            frames[f] = pd.DataFrame(
                {s: df[f].reindex(index) if f in df else pd.Series(index=index, dtype=float)
                 for s, df in per_symbol.items()},
                index=index,
            ).astype(float)
        return cls(frames, timeframe, periods_per_year)

    @property
    def index(self) -> pd.DatetimeIndex:
        return self.frames["close"].index

    @property
    def symbols(self) -> List[str]:
        return list(self.frames["close"].columns)

    def field(self, name: str) -> pd.DataFrame:
        return self.frames[name]

    @property
    def open(self) -> pd.DataFrame:
        return self.frames["open"]

    @property
    def close(self) -> pd.DataFrame:
        return self.frames["close"]

    def upto(self, n: int) -> "Bars":
        """First n rows only (used by the causality probe)."""
        return Bars({k: v.iloc[:n] for k, v in self.frames.items()}, self.timeframe,
                    self.periods_per_year, self._meta_rows(lambda v: v.iloc[:n]))

    def slice(self, start=None, end=None) -> "Bars":
        return Bars({k: v.loc[start:end] for k, v in self.frames.items()}, self.timeframe,
                    self.periods_per_year, self._meta_rows(lambda v: v.loc[start:end]))

    def take(self, keep) -> "Bars":
        """Rows where boolean array ``keep`` is True."""
        return Bars({k: v.loc[keep] for k, v in self.frames.items()}, self.timeframe,
                    self.periods_per_year, self._meta_rows(lambda v: v.loc[keep]))


class DataSource:
    """Base class for data plugins.

    Implement ``load_symbol``; the base handles multi-symbol alignment.
    ``load_symbol`` must return a DataFrame indexed by UTC bar-open timestamps
    with float columns open/high/low/close/volume. Missing values stay NaN.
    """

    name = "base"
    default_periods_per_year = 365

    def __init__(self, root: Any = None, config: Optional[dict] = None) -> None:
        self.root = root
        self.config = config or {}

    def load_symbol(self, symbol: str, timeframe: str, start: Optional[str],
                    end: Optional[str], options: dict) -> pd.DataFrame:
        raise NotImplementedError

    def periods_per_year(self, timeframe: str) -> int:
        per_day = {"1d": 1, "4h": 6, "1h": 24, "15m": 96, "5m": 288, "1m": 1440}
        if timeframe == "1w":
            return 52
        base = self.default_periods_per_year
        return base * per_day.get(timeframe, 1)

    def load(self, symbols: List[str], timeframe: str, start: Optional[str], end: Optional[str],
             options: Optional[dict] = None) -> Bars:
        options = options or {}
        per = {}
        for s in symbols:
            df = self.load_symbol(s, timeframe, start, end, options)
            df = _normalise(df)
            per[s] = df
        ppy = int(options.get("periods_per_year") or self.periods_per_year(timeframe))
        return Bars.from_symbol_frames(per, timeframe, ppy)


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    if not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index, utc=True)
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    df = df.sort_index()
    if df.index.has_duplicates:
        raise ValueError("duplicate timestamps in data: point-in-time alignment requires unique bars")
    for c in FIELDS:
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")  # bad cells -> NaN, never 0
    return df


@dataclass
class GateResult:
    gate: str
    status: str  # PASS | FAIL | ERROR
    detail: str = ""
    data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"gate": self.gate, "status": self.status, "detail": self.detail, "data": self.data}


class Gate:
    """Base class for validation gates. Override what you need."""

    name = "base"

    def before_run(self, ctx, run) -> Optional[GateResult]:
        return None

    def after_run(self, ctx, run, result: dict) -> Optional[GateResult]:
        return None


@dataclass
class Run:
    """Everything a gate may look at during one run."""

    lab: Any
    hypothesis_id: str
    phase: str
    spec: dict
    seal_hash: str
    seal_event: dict
    metrics: Dict[str, Any] = field(default_factory=dict)
    data_range: Dict[str, Any] = field(default_factory=dict)
    # Filled by the pipeline for validation gates: "bars", "evaluate" (params -> net returns
    # in the evaluation window), "param_grid", "returns", "extra_files" (name -> DataFrame).
    artifacts: Dict[str, Any] = field(default_factory=dict)
