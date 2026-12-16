# Automation (optional)

Everything in this lab runs from chat or the CLI. Automation is optional and only ever runs the
same commands. Paper trading is a **simulation**: no broker, no exchange keys, no real orders.
Nothing below needs a secret.

Idempotency is the safety net for every scheduler: `python -m qlab paper step` writes one ledger
entry per new complete bar and does nothing for a bar it already processed, so a duplicate or late
run is harmless. `python -m qlab verify` checks the research ledger, seals, results and the paper
ledger; a scheduled run should stop if it fails.

## What a daily run does

```
python -m qlab verify          # stop if anything was tampered with
python -m qlab paper step      # every active session, each new complete bar once
python -m qlab paper status    # bars, return, Sharpe so far vs in-sample, max DD, tracking error
```

Outputs: `paper/ledger.jsonl` (append-only, hash-chained, commit it), `reports/paper/<id>.html`
and the paper section of `reports/index.html`.

**Data freshness.** The paper feed reads through the hypothesis' own data plugins. A universe
whose assets use `yfinance`, `binance_public` or `ccxt` pulls the latest public bars by itself.
A `csv` universe only sees new bars after the CSVs are refreshed, e.g.
`python -m qlab fetch --source yfinance --symbol SPY --out data/sample/SPY_1d.csv.gz`.
Each paper step stores the prices it used (`bar_sha256`); if a provider later revises a bar,
the shadow backtest differs and the tracking error shows it.

## (a) Factory Automations / Workstreams

In the Factory app, open this repository and create a scheduled automation (Automations or a
Workstream with a schedule, whichever your plan offers), for example daily at 23:00 your time on
weekdays, with this prompt:

```
/paper-step
Then, if any session reports a tracking error above 1% a year or `python -m qlab verify` is not OK,
summarise it in one line. Do not edit any file under sealed/, ledger/, results/ or paper/.
```

Use the `trader` droid if you want the run restricted to `Read`, `LS` and `Execute`. The project
hook still blocks edits to `sealed/`, `ledger/`, `results/` and `paper/`. Check Factory's own
documentation for the exact scheduling UI and which plans include it; nothing in this repository
depends on it.

## (b) GitHub Actions (keyless cron), disabled by default

`.github/workflows/paper.yml` runs on weekdays at 22:30 UTC and on manual dispatch, but **only if
the repository variable `QLAB_PAPER_ENABLED` is `true`**:

1. Start a session locally and push it: `python -m qlab paper start <id>`, commit `paper/`.
2. GitHub → Settings → Secrets and variables → Actions → **Variables**: add
   `QLAB_PAPER_ENABLED = true`. Optional: `QLAB_PAPER_BRANCH` (default `paper-trading`) and
   `QLAB_PAPER_FETCH` (space separated `source:symbol:path`, refreshed before each step).
3. The job installs the lab, verifies, steps, verifies again and pushes `paper/`, refreshed data
   and `reports/paper/` to the paper branch with the built-in `GITHUB_TOKEN`. No other secret is
   read. The default branch is never written.

To stop: set the variable to anything else, or `python -m qlab paper stop <id>`.

## (c) Local cron / Windows Task Scheduler

macOS / Linux (`crontab -e`), weekdays 23:05 local time:

```
5 23 * * 1-5 cd /path/to/factory-quant-lab && python3 -m qlab verify && python3 -m qlab paper step >> paper/cron.log 2>&1
```

Windows (PowerShell, once):

```powershell
$a = New-ScheduledTaskAction -Execute "py" -Argument "-3 -m qlab paper step" -WorkingDirectory "C:\path\to\factory-quant-lab"
$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 11:05pm
Register-ScheduledTask -TaskName "qlab-paper-step" -Action $a -Trigger $t
```

`paper/cron.log` is not part of the hash chain; add it to `.gitignore` if you do not want it.

## Nightly research runs

Backtests are one-shot by design (one run per seal), so there is nothing to "re-run nightly".
What can be scheduled is `python -m qlab audit` (corrected verdicts get stricter as attempts
grow) and `python -m qlab verify`, which CI already runs on every push.
