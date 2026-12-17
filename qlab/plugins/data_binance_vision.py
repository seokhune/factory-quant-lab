"""data.binance_vision - Binance public data archive (https://data.binance.vision). No key, stdlib only.

Monthly zip files from the public S3 archive, verified against their ``.CHECKSUM`` (SHA-256)
files and cached under ``data/cache/binance_vision/`` (git-ignored). Works where the live
REST APIs are unreachable.

Universe options (``universe.options`` or ``assets[].options``):

* ``market``: ``um`` (USD-M perpetual futures, default) or ``spot``
* ``kind``: ``klines`` (default) or ``markPriceKlines`` (um only)
* ``refresh``: true to ignore the cache

Funding rates (um only) are read with ``BinanceVisionSource.load_funding(symbol, start, end)``
and are used by the ``execution.lean`` plugin to charge funding on held perpetual positions.

Listing ledger (delisted-inclusive, for point-in-time universes)::

    python -m qlab.plugins.data_binance_vision ledger --out data/universes/binance_listing_ledger.csv
    python -m qlab.plugins.data_binance_vision membership --ledger data/universes/binance_listing_ledger.csv \
        --market um --symbols BTCUSDT,ETHUSDT --out data/universes/my_perps.csv

The ledger has one row per (market, symbol): first/last month with a monthly archive file, the
exact last daily file for symbols no longer in the latest month (``last_day``), and ``status``
(``trading`` or ``delisted``, inferred from the archive). Monthly archives lag by up to a month,
so a symbol is only called delisted when its last month is older than the newest month in the
archive. Market data stays subject to Binance's terms of use.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import io
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

from qlab.core.types import DataSource

ARCHIVE = "https://data.binance.vision"
LISTING = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
KLINE_COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume",
              "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]
MARKETS = ("spot", "um")
LEDGER_COLUMNS = ["market", "symbol", "first_month", "last_month", "n_months", "last_day", "status"]


class ChecksumError(RuntimeError):
    pass


class NotInArchive(FileNotFoundError):
    pass


# -- network (single choke point, mocked in tests) ----------------------------------------------
def http_get(url: str, timeout: float = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "factory-quant-lab"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise NotInArchive(url) from exc
        raise


def list_prefix(prefix: str, delimiter: str = "/") -> Tuple[List[str], List[str]]:
    """All keys and common prefixes under ``prefix`` (S3 ListObjects v1, follows pagination)."""
    keys, prefixes, marker = [], [], ""
    while True:
        q = {"prefix": prefix, "delimiter": delimiter}
        if marker:
            q["marker"] = marker
        root = ET.fromstring(http_get(LISTING + "?" + urllib.parse.urlencode(q)))
        ns = root.tag[: root.tag.index("}") + 1] if root.tag.startswith("{") else ""
        page_keys = [e.text for e in root.iter(f"{ns}Key")]
        page_pref = [e.text for e in root.iter(f"{ns}Prefix") if e.text and e.text != prefix]
        keys += page_keys
        prefixes += page_pref
        trunc = (root.findtext(f"{ns}IsTruncated") or "false").lower() == "true"
        if not trunc:
            return keys, prefixes
        marker = root.findtext(f"{ns}NextMarker") or (page_keys or page_pref)[-1]


# -- paths ---------------------------------------------------------------------------------------
def _market_root(market: str, freq: str = "monthly") -> str:
    if market == "spot":
        return f"data/spot/{freq}"
    if market == "um":
        return f"data/futures/um/{freq}"
    raise ValueError(f"market must be one of {MARKETS}")


def symbol_prefix(market: str, kind: str, symbol: str, interval: Optional[str] = "1d",
                  freq: str = "monthly") -> str:
    if kind not in ("klines", "markPriceKlines", "fundingRate"):
        raise ValueError(f"unknown kind {kind}")
    if kind != "klines" and market != "um":
        raise ValueError(f"{kind} exists only for market 'um'")
    base = f"{_market_root(market, freq)}/{kind}/{symbol}/"
    return base if kind == "fundingRate" else base + f"{interval}/"


def month_key(market: str, kind: str, symbol: str, interval: str, month: str) -> str:
    stem = f"{symbol}-fundingRate-{month}" if kind == "fundingRate" else f"{symbol}-{interval}-{month}"
    return symbol_prefix(market, kind, symbol, interval) + stem + ".zip"


_MONTH = re.compile(r"-(\d{4}-\d{2})\.zip$")
_DAY = re.compile(r"-(\d{4}-\d{2}-\d{2})\.zip$")


def available_months(market: str, kind: str, symbol: str, interval: str = "1d") -> List[str]:
    keys, _ = list_prefix(symbol_prefix(market, kind, symbol, interval))
    return sorted({m.group(1) for k in keys if (m := _MONTH.search(k))})


# -- download + verify + cache -------------------------------------------------------------------
def verify_checksum(payload: bytes, checksum_text: str, name: str) -> None:
    parts = checksum_text.strip().split()
    if not parts or not re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
        raise ChecksumError(f"{name}: malformed .CHECKSUM file")
    got = hashlib.sha256(payload).hexdigest()
    if got.lower() != parts[0].lower():
        raise ChecksumError(f"{name}: SHA-256 mismatch (archive {parts[0][:12]}..., got {got[:12]}...)")


def fetch_verified(key: str, cache_root: Optional[Path], refresh: bool = False) -> bytes:
    """Download ``key`` and its ``.CHECKSUM``; verify; cache both. Cached copies are re-verified."""
    path = (cache_root / key) if cache_root is not None else None
    if path is not None and path.exists() and path.with_name(path.name + ".CHECKSUM").exists() and not refresh:
        payload = path.read_bytes()
        verify_checksum(payload, path.with_name(path.name + ".CHECKSUM").read_text(), path.name)
        return payload
    payload = http_get(f"{ARCHIVE}/{key}")
    check = http_get(f"{ARCHIVE}/{key}.CHECKSUM").decode("utf-8", "replace")
    verify_checksum(payload, check, key.rsplit("/", 1)[-1])
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        path.with_name(path.name + ".CHECKSUM").write_text(check, encoding="utf-8")
    return payload


def _read_zip_csv(payload: bytes) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        names = [n for n in z.namelist() if n.endswith(".csv")]
        if len(names) != 1:
            raise ValueError("archive zip must contain exactly one CSV")
        raw = z.read(names[0]).decode("utf-8")
    first = raw.split("\n", 1)[0]
    header = 0 if re.search(r"[A-Za-z_]", first) else None   # newer files have a header row
    return pd.read_csv(io.StringIO(raw), header=header)


def _to_utc(ms) -> pd.DatetimeIndex:
    v = pd.to_numeric(pd.Series(ms), errors="coerce")
    # spot files from 2025 on use microseconds; earlier files and futures use milliseconds
    unit_us = v > 1e14
    out = pd.to_datetime(v.where(~unit_us, v / 1000.0), unit="ms", utc=True)
    return pd.DatetimeIndex(out)


def parse_klines(payload: bytes) -> pd.DataFrame:
    df = _read_zip_csv(payload)
    if df.columns[0] != "open_time":
        df = df.iloc[:, : len(KLINE_COLS)]
        df.columns = KLINE_COLS[: df.shape[1]]
    idx = _to_utc(df["open_time"])
    out = pd.DataFrame({c: pd.to_numeric(df[c], errors="coerce").to_numpy() for c in
                        ("open", "high", "low", "close", "volume")}, index=idx)
    return out


def parse_funding(payload: bytes) -> pd.Series:
    df = _read_zip_csv(payload)
    if "calc_time" not in df.columns:              # very old layout without a header
        df = df.iloc[:, :3]
        df.columns = ["calc_time", "funding_interval_hours", "last_funding_rate"]
    s = pd.Series(pd.to_numeric(df["last_funding_rate"], errors="coerce").to_numpy(),
                  index=_to_utc(df["calc_time"]), name="funding_rate")
    return s


def _utc(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tz is None else t.tz_convert("UTC")


def _months_between(start, end, months: List[str]) -> List[str]:
    lo = pd.Timestamp(start).strftime("%Y-%m") if start else "0000-00"
    hi = pd.Timestamp(end).strftime("%Y-%m") if end else "9999-99"
    return [m for m in months if lo <= m <= hi]


class BinanceVisionSource(DataSource):
    name = "binance_vision"

    def _cache_root(self) -> Optional[Path]:
        if self.config.get("cache") is False or self.root is None:
            return None
        return Path(self.root) / self.config.get("cache_dir", "data/cache/binance_vision")

    def _months(self, market, kind, symbol, interval, refresh):
        memo = self.__dict__.setdefault("_listing_memo", {})   # one listing per symbol per session
        key = (market, kind, symbol, interval)
        if refresh or key not in memo:
            memo[key] = available_months(market, kind, symbol, interval)
        return memo[key]

    def _frames(self, market, kind, symbol, interval, start, end, refresh):
        months = _months_between(start, end, self._months(market, kind, symbol, interval, refresh))
        if not months:
            raise NotInArchive(f"{market}/{kind}/{symbol}: no monthly archive files in the requested range")
        cache = self._cache_root()
        return [fetch_verified(month_key(market, kind, symbol, interval, m), cache, refresh) for m in months]

    def load_symbol(self, symbol, timeframe, start, end, options):
        market = options.get("market", self.config.get("market", "um"))
        kind = options.get("kind", "klines")
        if kind == "fundingRate":
            raise ValueError("use load_funding() for funding rates")
        sym = symbol.replace("/", "").upper()
        parts = [parse_klines(p) for p in self._frames(market, kind, sym, timeframe, start, end,
                                                        bool(options.get("refresh")))]
        df = pd.concat(parts).sort_index()
        df = df[~df.index.duplicated(keep="last")]
        if start:
            df = df.loc[_utc(start):]
        if end:
            df = df.loc[:_utc(end)]
        if kind == "markPriceKlines":
            df["volume"] = float("nan")          # mark price has no traded volume: NaN, never 0
        return df

    def load_funding(self, symbol: str, start=None, end=None, refresh: bool = False) -> pd.Series:
        """USD-M funding rate events (index = funding time UTC, value = rate per event).

        ``start`` / ``end`` are inclusive timestamps (a date string means 00:00 UTC that day)."""
        sym = symbol.replace("/", "").upper()
        s = pd.concat([parse_funding(p) for p in
                       self._frames("um", "fundingRate", sym, None, start, end, refresh)]).sort_index()
        s = s[~s.index.duplicated(keep="last")]
        if start is not None:
            s = s.loc[_utc(start):]
        if end is not None:
            s = s.loc[:_utc(end)]
        return s


# -- delisted-inclusive listing ledger -----------------------------------------------------------
def _month_end(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return f"{month}-{calendar.monthrange(y, m)[1]:02d}"


def _ledger_rows(market: str, interval: str, workers: int, refine: bool,
                 symbols: Optional[Iterable[str]] = None, reference: str = "BTCUSDT") -> List[dict]:
    root = f"{_market_root(market)}/klines/"
    if symbols is None:
        _, prefixes = list_prefix(root)
        symbols = [p[len(root):].strip("/") for p in prefixes]
    symbols = sorted(set(symbols))

    def months(sym):
        try:
            return sym, available_months(market, "klines", sym, interval)
        except NotInArchive:
            return sym, []

    lookup = sorted(set(symbols) | {reference})   # the reference pins the newest archive month
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        found = dict(ex.map(months, lookup))
    latest = max((m[-1] for m in found.values() if m), default=None)
    rows = []
    for sym in symbols:
        ms = found.get(sym) or []
        if not ms:
            continue
        status = "trading" if ms[-1] == latest else "delisted"
        rows.append({"market": market, "symbol": sym, "first_month": ms[0], "last_month": ms[-1],
                     "n_months": len(ms), "last_day": "", "status": status})

    def last_day(row):
        try:
            keys, _ = list_prefix(symbol_prefix(market, "klines", row["symbol"], interval, freq="daily"))
            days = sorted({m.group(1) for k in keys if (m := _DAY.search(k))})
        except NotInArchive:
            days = []
        # daily files of the last listed month pin the delisting day; otherwise fall back to month end
        days = [d for d in days if d.startswith(row["last_month"])]
        return days[-1] if days else _month_end(row["last_month"])

    if refine:
        dl = [r for r in rows if r["status"] == "delisted"]
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            for r, d in zip(dl, ex.map(last_day, dl)):
                r["last_day"] = d
    return rows


def build_listing_ledger(out: Optional[Path] = None, markets: Iterable[str] = MARKETS, interval: str = "1d",
                         workers: int = 16, refine: bool = True,
                         symbols: Optional[Dict[str, Iterable[str]]] = None) -> pd.DataFrame:
    """Crawl the S3 listing once: first/last monthly kline file per symbol, delisted included."""
    rows = []
    for mk in markets:
        rows += _ledger_rows(mk, interval, workers, refine, (symbols or {}).get(mk))
    df = pd.DataFrame(rows, columns=LEDGER_COLUMNS)
    if out is not None:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(out, index=False, lineterminator="\n")
    return df


def load_ledger(path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    need = {"market", "symbol", "first_month", "last_month", "status"}
    if not need <= set(df.columns):
        raise ValueError(f"listing ledger needs columns {sorted(need)}")
    if "last_day" not in df.columns:
        df["last_day"] = ""
    return df


def listing_window(row) -> Tuple[pd.Timestamp, Optional[pd.Timestamp]]:
    """(first possible member day, last possible member day or None while trading)."""
    start = pd.Timestamp(row["first_month"] + "-01")
    if row["status"] != "delisted":
        return start, None
    return start, pd.Timestamp(row["last_day"] or _month_end(row["last_month"]))


def ledger_to_membership(ledger: pd.DataFrame, market: str, symbols: Iterable[str],
                         out: Optional[Path] = None) -> pd.DataFrame:
    """symbol,start,end membership rows from the ledger (delisted symbols keep their end date)."""
    sub = ledger[ledger["market"] == market].set_index("symbol")
    rows = []
    for s in symbols:
        if s not in sub.index:
            raise KeyError(f"{s} is not in the {market} listing ledger")
        start, end = listing_window(sub.loc[s])
        rows.append({"symbol": s, "start": str(start.date()), "end": "" if end is None else str(end.date())})
    df = pd.DataFrame(rows, columns=["symbol", "start", "end"])
    if out is not None:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(out, index=False, lineterminator="\n")
    return df


def apply(ctx, config):
    ctx.register("data", "binance_vision", BinanceVisionSource(ctx.root, config))


def main(argv=None) -> int:  # pragma: no cover - manual network tool
    ap = argparse.ArgumentParser(prog="python -m qlab.plugins.data_binance_vision")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ledger", help="crawl the archive listing into a delisted-inclusive CSV")
    a.add_argument("--out", required=True)
    a.add_argument("--markets", default="spot,um")
    a.add_argument("--interval", default="1d")
    a.add_argument("--workers", type=int, default=16)
    a.add_argument("--no-refine", action="store_true", help="skip exact last-day lookup for delisted symbols")
    b = sub.add_parser("membership", help="write a symbol,start,end membership file from the ledger")
    b.add_argument("--ledger", required=True)
    b.add_argument("--market", default="um")
    b.add_argument("--symbols", required=True)
    b.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "ledger":
        df = build_listing_ledger(Path(args.out), args.markets.split(","), args.interval, args.workers,
                                  not args.no_refine)
        print(f"{len(df)} symbols ({(df['status'] == 'delisted').sum()} delisted) -> {args.out}")
    else:
        df = ledger_to_membership(load_ledger(args.ledger), args.market, args.symbols.split(","), Path(args.out))
        print(f"{len(df)} membership rows -> {args.out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
