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
