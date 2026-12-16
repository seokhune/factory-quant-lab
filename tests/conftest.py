import shutil
from pathlib import Path

import pytest

from qlab.core.lab import Lab
from qlab.core.loader import build_context

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def lab_dir(tmp_path, monkeypatch):
    d = tmp_path / "lab"
    d.mkdir()
    shutil.copy(REPO / "lab.yaml", d / "lab.yaml")
    shutil.copytree(REPO / "data" / "sample", d / "data" / "sample")
    shutil.copytree(REPO / "data" / "universes", d / "data" / "universes")
    shutil.copytree(REPO / "examples", d / "examples")
    for sub in ("hypotheses", "sealed", "ledger", "results", "strategies", "plugins"):
        (d / sub).mkdir(exist_ok=True)
    shutil.copy(REPO / "examples" / "btc-sma-50-200.yaml", d / "hypotheses" / "btc-sma-50-200.yaml")
    monkeypatch.delenv("QLAB_ROOT", raising=False)
    return d


def make(lab_dir):
    lab = Lab(lab_dir)
    return lab, build_context(lab)


def new_hypothesis(lab_dir, hid, **changes):
    import yaml
    spec = yaml.safe_load((lab_dir / "examples" / "btc-sma-50-200.yaml").read_text())
    spec["id"] = hid
    spec.update(changes)
    (lab_dir / "hypotheses" / f"{hid}.yaml").write_text(yaml.safe_dump(spec))
    return hid


def force_writable(path):
    import os
    import stat
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)


def multi_bars(closes: dict, start="2021-01-04", calendars=None, opens=None, member=None):
    """Tiny aligned multi-asset Bars (business-day grid) for engine tests."""
    import pandas as pd
    from qlab.core.types import Asset, Bars
    n = len(next(iter(closes.values())))
    idx = pd.bdate_range(start, periods=n, tz="UTC")
    c = pd.DataFrame(closes, index=idx, dtype=float)
    o = pd.DataFrame(opens, index=idx, dtype=float) if opens else c.copy()
    frames = {"open": o, "high": c, "low": c, "close": c, "volume": c * 0 + 1}
    assets = {s: Asset(s, "csv", asset_class=(calendars or {}).get(s, "etf")) for s in closes}
    stale = pd.DataFrame(False, index=idx, columns=list(closes))
    masks = {"stale": stale, "missing": stale.copy(), "session": ~stale,
             "member": member if member is not None else ~stale}
    return Bars(frames, "1d", 252, {"assets": assets, "masks": masks, "base_currency": "USD",
                                    "policy": {"grid": "business_days"}})
