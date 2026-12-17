"""data.binance_vision + listing ledger + universe_pit ledger check (network fully mocked)."""
import hashlib
import io
import zipfile

import numpy as np
import pandas as pd
import pytest

from qlab.core.types import ERROR, PASS, Run
from qlab.plugins import data_binance_vision as bv
from qlab.plugins.gate_universe_pit import UniversePitGate, listing_problems
from conftest import multi_bars

LIST = bv.LISTING


def _zip(name, text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    return buf.getvalue()


def _kl(day0, n, header=False, us=False, base=100.0):
    rows = []
    for i in range(n):
        t = int((pd.Timestamp(day0, tz="UTC") + pd.Timedelta(days=i)).timestamp() * 1000)
        if us:
            t *= 1000
        p = base + i
        rows.append(f"{t},{p},{p + 2},{p - 2},{p + 1},{10 + i},{t + 86399999},0,1,0,0,0")
    head = ",".join(bv.KLINE_COLS) + "\n" if header else ""
    return head + "\n".join(rows) + "\n"


def _listing(keys=(), prefixes=(), truncated=False, next_marker=None):
    ks = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in keys)
    ps = "".join(f"<CommonPrefixes><Prefix>{p}</Prefix></CommonPrefixes>" for p in prefixes)
    nm = f"<NextMarker>{next_marker}</NextMarker>" if next_marker else ""
    return (f'<?xml version="1.0"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            f"<IsTruncated>{'true' if truncated else 'false'}</IsTruncated>{nm}{ks}{ps}</ListBucketResult>").encode()


class FakeNet:
    def __init__(self):
        self.files = {}      # key -> bytes
        self.listings = {}   # prefix -> bytes (or list of pages keyed by marker)
        self.calls = []

    def add(self, key, payload, bad_checksum=False):
        self.files[key] = payload
        h = hashlib.sha256(payload).hexdigest()
        if bad_checksum:
            h = "0" * 64
        self.files[key + ".CHECKSUM"] = f"{h}  {key.rsplit('/', 1)[-1]}\n".encode()

    def __call__(self, url, timeout=60):
        self.calls.append(url)
        if url.startswith(LIST):
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(url).query)
            pref, marker = q["prefix"][0], q.get("marker", [""])[0]
            v = self.listings.get((pref, marker), self.listings.get(pref))
            if v is None:
                return _listing()
            return v
        key = url[len(bv.ARCHIVE) + 1:]
        if key not in self.files:
            raise bv.NotInArchive(url)
        return self.files[key]


@pytest.fixture
def net(monkeypatch):
    f = FakeNet()
    monkeypatch.setattr(bv, "http_get", f)
    return f


def _setup_btc(net, bad=False):
    k1 = bv.month_key("um", "klines", "BTCUSDT", "1d", "2024-01")
    k2 = bv.month_key("um", "klines", "BTCUSDT", "1d", "2024-02")
    net.add(k1, _zip("a.csv", _kl("2024-01-01", 31)))
    net.add(k2, _zip("b.csv", _kl("2024-02-01", 29, header=True, base=200)), bad_checksum=bad)
    net.listings[bv.symbol_prefix("um", "klines", "BTCUSDT", "1d")] = _listing([k1, k1 + ".CHECKSUM", k2, k2 + ".CHECKSUM"])
    return k1, k2


def test_parse_headerless_header_and_microseconds():
    a = bv.parse_klines(_zip("x.csv", _kl("2020-01-01", 3)))
    b = bv.parse_klines(_zip("x.csv", _kl("2025-01-01", 3, header=True, us=True)))
    assert a.index[0] == pd.Timestamp("2020-01-01", tz="UTC") and a["close"].iloc[0] == 101
    assert b.index[0] == pd.Timestamp("2025-01-01", tz="UTC")      # spot 2025+ timestamps are microseconds
    assert list(a.columns) == ["open", "high", "low", "close", "volume"]


def test_load_verifies_checksum_and_caches(tmp_path, net):
    k1, k2 = _setup_btc(net)
    src = bv.BinanceVisionSource(tmp_path, {})
    df = src.load_symbol("BTCUSDT", "1d", "2024-01-05", "2024-02-10", {})
    assert df.index[0] == pd.Timestamp("2024-01-05", tz="UTC") and df.index[-1] == pd.Timestamp("2024-02-10", tz="UTC")
    assert df.index.is_unique and df["close"].notna().all()
    cached = tmp_path / "data" / "cache" / "binance_vision" / k1
    assert cached.exists() and cached.with_name(cached.name + ".CHECKSUM").exists()
    n = len([c for c in net.calls if not c.startswith(LIST)])
    src.load_symbol("BTCUSDT", "1d", "2024-01-05", "2024-02-10", {})
    assert len([c for c in net.calls if not c.startswith(LIST)]) == n       # served from verified cache
    cached.write_bytes(cached.read_bytes()[:-3] + b"xyz")                   # tampered cache -> refused
    with pytest.raises(bv.ChecksumError):
        src.load_symbol("BTCUSDT", "1d", "2024-01-05", "2024-01-10", {})


def test_checksum_mismatch_is_refused_and_not_cached(tmp_path, net):
    _, k2 = _setup_btc(net, bad=True)
    src = bv.BinanceVisionSource(tmp_path, {})
    with pytest.raises(bv.ChecksumError):
        src.load_symbol("BTCUSDT", "1d", "2024-01-01", "2024-02-28", {})
    assert not (tmp_path / "data" / "cache" / "binance_vision" / k2).exists()


def test_no_months_in_range_raises(tmp_path, net):
    _setup_btc(net)
    with pytest.raises(bv.NotInArchive):
        bv.BinanceVisionSource(tmp_path, {}).load_symbol("BTCUSDT", "1d", "2019-01-01", "2019-06-01", {})


def test_mark_price_volume_is_nan_and_funding(tmp_path, net):
    km = bv.month_key("um", "markPriceKlines", "BTCUSDT", "1d", "2024-01")
    net.add(km, _zip("m.csv", _kl("2024-01-01", 31, header=True)))
    net.listings[bv.symbol_prefix("um", "markPriceKlines", "BTCUSDT", "1d")] = _listing([km])
    df = bv.BinanceVisionSource(tmp_path, {}).load_symbol("BTCUSDT", "1d", None, None, {"kind": "markPriceKlines"})
    assert df["volume"].isna().all() and df["close"].notna().all()
    kf = bv.month_key("um", "fundingRate", "BTCUSDT", None, "2024-01")
    t0 = int(pd.Timestamp("2024-01-01", tz="UTC").timestamp() * 1000)
    rows = "\n".join(f"{t0 + i * 8 * 3600 * 1000},8,{0.0001 * (i + 1)}" for i in range(6))
    net.add(kf, _zip("f.csv", "calc_time,funding_interval_hours,last_funding_rate\n" + rows + "\n"))
    net.listings[bv.symbol_prefix("um", "fundingRate", "BTCUSDT")] = _listing([kf])
    f = bv.BinanceVisionSource(tmp_path, {}).load_funding("BTCUSDT", pd.Timestamp("2024-01-01", tz="UTC"),
                                                          pd.Timestamp("2024-01-01 23:59", tz="UTC"))
    assert len(f) == 3 and f.iloc[0] == pytest.approx(0.0001)
    with pytest.raises(ValueError):
        bv.symbol_prefix("spot", "fundingRate", "BTCUSDT")


def test_listing_pagination(net):
    pref = "data/futures/um/monthly/klines/"
    net.listings[(pref, "")] = _listing(prefixes=[pref + "AUSDT/"], truncated=True, next_marker=pref + "AUSDT/")
    net.listings[(pref, pref + "AUSDT/")] = _listing(prefixes=[pref + "BUSDT/"])
    _, prefixes = bv.list_prefix(pref)
    assert prefixes == [pref + "AUSDT/", pref + "BUSDT/"]


def _ledger_net(net):
    root = "data/futures/um/monthly/klines/"
    net.listings[root] = _listing(prefixes=[root + s + "/" for s in ("BTCUSDT", "OLDUSDT", "NEWUSDT")])

    def months(sym, ms):
        keys = [bv.month_key("um", "klines", sym, "1d", m) for m in ms]
        net.listings[bv.symbol_prefix("um", "klines", sym, "1d")] = _listing(keys + [k + ".CHECKSUM" for k in keys])

    months("BTCUSDT", ["2020-01", "2020-02", "2024-11"])
    months("OLDUSDT", ["2021-03", "2022-05"])
    months("NEWUSDT", ["2024-06", "2024-11"])
    dpref = bv.symbol_prefix("um", "klines", "OLDUSDT", "1d", freq="daily")
    net.listings[dpref] = _listing([dpref + f"OLDUSDT-1d-2022-05-{d:02d}.zip" for d in (11, 12, 13)])


def test_listing_ledger_includes_delisted(tmp_path, net):
    _ledger_net(net)
    out = tmp_path / "ledger.csv"
    df = bv.build_listing_ledger(out, markets=["um"], workers=2)
    assert out.exists() and out.read_bytes().count(b"\r") == 0
    led = bv.load_ledger(out).set_index("symbol")
    assert led.loc["OLDUSDT", "status"] == "delisted" and led.loc["OLDUSDT", "last_day"] == "2022-05-13"
    assert led.loc["BTCUSDT", "status"] == "trading" and led.loc["NEWUSDT", "first_month"] == "2024-06"
    m = bv.ledger_to_membership(bv.load_ledger(out), "um", ["BTCUSDT", "OLDUSDT", "NEWUSDT"])
    m = m.set_index("symbol")
    assert m.loc["OLDUSDT", "end"] == "2022-05-13" and m.loc["BTCUSDT", "end"] == ""
    assert m.loc["NEWUSDT", "start"] == "2024-06-01"
    with pytest.raises(KeyError):
        bv.ledger_to_membership(bv.load_ledger(out), "um", ["NOPE"])
    # a subset crawl still knows the newest archive month through the reference symbol
    sub = bv.build_listing_ledger(None, markets=["um"], workers=1, symbols={"um": ["OLDUSDT"]})
    assert list(sub["status"]) == ["delisted"]


LEDGER = pd.DataFrame([
    {"market": "um", "symbol": "AUSDT", "first_month": "2021-01", "last_month": "2026-11", "n_months": "71",
     "last_day": "", "status": "trading"},
    {"market": "um", "symbol": "BUSDT", "first_month": "2021-01", "last_month": "2021-01", "n_months": "1",
     "last_day": "2021-01-06", "status": "delisted"},
])


def _spec(symbols=("AUSDT", "BUSDT")):
    return {"universe": {"assets": [{"symbol": s, "source": "binance_vision", "asset_class": "crypto",
                                     "currency": "USD", "options": {"market": "um"}} for s in symbols],
                         "survivorship": {"membership": "m.csv"}}}


def test_listing_problems_pre_listing_and_post_delisting():
    closes = {"AUSDT": [1.0] * 6, "BUSDT": [1.0] * 6}
    full = multi_bars(closes, start="2021-01-04")                     # 2021-01-04 .. 2021-01-11
    member = full.mask("member").copy()
    member.loc[member.index > pd.Timestamp("2021-01-06", tz="UTC"), "BUSDT"] = False
    ok = multi_bars(closes, start="2021-01-04", member=member)
    assert listing_problems(ok, _spec(), LEDGER) == []
    probs = listing_problems(full, _spec(), LEDGER)
    assert probs == ["BUSDT: member until 2021-01-11 but delisted 2021-01-06"]
    early = listing_problems(multi_bars(closes, start="2020-12-28"), _spec(["AUSDT"]), LEDGER)
    assert len(early) == 1 and "pre-listing" in early[0]
    assert listing_problems(ok, _spec(["CUSDT"]), LEDGER) == ["CUSDT: not in the um listing ledger"]


def test_gate_fails_closed_on_unreadable_ledger(tmp_path):
    b = multi_bars({"AUSDT": [1.0, 1.0, 1.0]}, start="2021-01-04")
    run = Run(lab=None, hypothesis_id="x", phase="insample", spec=_spec(["AUSDT"]), seal_hash="", seal_event={},
              artifacts={"bars": b})
    ok = UniversePitGate({"listing_ledger": str(tmp_path / "ledger.csv")})
    LEDGER.to_csv(tmp_path / "ledger.csv", index=False)
    assert ok.after_run(None, run, {}).status == PASS
    bad = UniversePitGate({"listing_ledger": str(tmp_path / "missing.csv")})
    res = bad.after_run(None, run, {})
    assert res.status == ERROR and "listing ledger" in res.detail
    assert UniversePitGate().after_run(None, run, {}).status == PASS   # no ledger configured: unchanged
