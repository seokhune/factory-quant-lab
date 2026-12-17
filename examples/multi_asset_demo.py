"""End-to-end demo of the multi-asset example, including a short paper-trading replay.

Runs in a throwaway copy of the lab so your own ledger stays untouched:

    python examples/multi_asset_demo.py [--out DIR]

Steps: seal -> in-sample backtest -> report -> seal + run the holdout (this opens the holdout
window, which is what makes a replay over stored data legitimate) -> paper start --replay-from
2026-11-02 (labelled exploratory if the corrected verdict is not PASS) -> 5 single-bar steps,
then the rest of the stored month in one step -> a repeated step (no-op) -> status -> verify.
Everything here is a simulation on stored public data; no order is sent anywhere.
"""
from __future__ import annotations

import argparse
import shutil
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HID = "multi-inverse-vol"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="lab copy folder (default: a new temp folder)")
    args = ap.parse_args()
    lab = Path(args.out or tempfile.mkdtemp(prefix="qlab-demo-"))
    lab.mkdir(parents=True, exist_ok=True)
    shutil.copy(REPO / "lab.yaml", lab / "lab.yaml")
    for d in ("data", "examples"):
        shutil.copytree(REPO / d, lab / d, dirs_exist_ok=True)
    (lab / "hypotheses").mkdir(exist_ok=True)
    shutil.copy(REPO / "examples" / f"{HID}.yaml", lab / "hypotheses" / f"{HID}.yaml")

    def q(*a, check=True):
        r = subprocess.run([sys.executable, "-m", "qlab", "--root", str(lab), *a], capture_output=True, text=True)
        print(f"$ qlab {' '.join(a)}\n{r.stdout}{r.stderr}".rstrip())
        if check and r.returncode not in (0, 3):
            raise SystemExit(r.returncode)
        return r

    token = re.search(r"confirm: ([0-9a-f]+)", q("show", HID, "--brief").stdout).group(1)
    q("seal", HID, "--confirm", token)   # in chat, the agent passes this only after the user's yes
    q("backtest", HID)
    q("report", HID)
    q("seal", HID, "--phase", "holdout")
    q("backtest", HID, "--phase", "holdout")
    q("report", HID)
    r = q("paper", "start", HID, "--replay-from", "2026-11-02", check=False)
    if r.returncode != 0 and "not PASS" in r.stderr:
        q("paper", "start", HID, "--replay-from", "2026-11-02", "--exploratory")
    for _ in range(5):
        q("paper", "step", HID)
    q("paper", "step", HID, "--until", "2026-11-30")
    q("paper", "step", HID, "--until", "2026-11-30")          # same bars again: nothing new
    q("paper", "status")
    q("verify")
    print(f"\nLab copy: {lab}\nReports: {lab / 'reports' / 'index.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
