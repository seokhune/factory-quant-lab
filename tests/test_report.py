import re
import subprocess
import sys

from conftest import make


def test_report_and_dashboard_generated(lab_dir):
    lab, ctx = make(lab_dir)
    p = ctx.get("pipeline")
    s = p.seal("btc-sma-50-200")
    p.run("btc-sma-50-200")
    out = p.report("btc-sma-50-200")
    html = (lab_dir / "reports" / "btc-sma-50-200" / "report.html").read_text(encoding="utf-8")
    for needle in (s["seal_hash"], "not investment advice", "CandlestickSeries", "createSeriesMarkers",
                   "Monthly returns", "corrected verdict", "Lightweight Charts"):
        assert needle in html
    idx = (lab_dir / "reports" / "index.html").read_text(encoding="utf-8")
    assert "btc-sma-50-200" in idx and "report.html" in idx


def test_cli_flow(lab_dir):
    run = lambda *a: subprocess.run([sys.executable, "-m", "qlab", "--root", str(lab_dir), *a],
                                    capture_output=True, text=True)
    assert run("new", "cli-demo", "--from", "examples/btc-sma-50-200.yaml").returncode == 0
    assert run("seal", "cli-demo").returncode == 1  # sealing needs the confirmation token
    token = re.search(r"confirm: ([0-9a-f]+)", run("show", "cli-demo", "--brief").stdout).group(1)
    assert run("seal", "cli-demo", "--confirm", token).returncode == 0
    r = run("backtest", "cli-demo")
    assert r.returncode in (0, 3) and "VERDICT" in r.stdout
    assert run("backtest", "cli-demo").returncode == 1  # rerun refused
    assert run("report", "cli-demo").returncode == 0
    assert run("audit").returncode == 0
    assert run("verify").returncode == 0
    assert (lab_dir / "reports" / "audit.json").exists()
