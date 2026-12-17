# Commands reference

## Chat commands (project skills)

| type in chat | runs |
|---|---|
| `/new-hypothesis <idea>` | draft + `qlab show` (spec, costs, token), then **stops for your yes**; after it `qlab run <id> --confirm <token> --brief` (seal → backtest → report → audit) |
| `/seal <id>` | `qlab show <id>`, your yes, then `qlab seal <id> --confirm <token>` |
| `/backtest <id>` | `qlab run <id> --sealed-only --brief` |
| `/report <id>` | `qlab report <id> --brief` (prints paths; `--open` only on your desktop) |
| `/audit` | `qlab verify --brief` + `qlab audit --brief` |
| `/lab-status` | `qlab status --brief` |
| `/new-universe <idea>` | draft a multi-asset universe, check coverage (`qlab universe <id>`) |
| `/walk-forward <id>` | add walk-forward, purged CV and PBO to a draft before sealing |
| `/paper-start <id>` | `qlab paper start <id>` (simulation, PASS only) |
| `/paper-step` | `qlab paper step` (idempotent per bar) + verify + status |
| `/paper-status` | `qlab paper status` / `report` |
| `/autopilot` | one unattended cycle for a scheduled Automation ([automation-unattended.md](automation-unattended.md)) |

Project droids in `.factory/droids/`: `researcher`, `registrar`, `backtester`, `lab-status`,
`auditor` (read-only), `trader` (paper simulation only, no order tools), `redteam` (read-only,
another model vendor than `researcher`). A project `PreToolUse` hook (`.factory/hooks.json` →
`.factory/hooks/guard.py`) blocks edits to `sealed/`, `ledger/`, `results/`, `paper/`, `autopilot/`
and `hypotheses/queue/`, and rejects chained shell commands.

## CLI

```
python -m qlab new <id> [--from examples/x.yaml] [--strategy sma_cross --params fast=50,slow=200]
python -m qlab show <id>                     # draft summary (costs explicit) + confirmation token
python -m qlab seal <id> --confirm <token> | seal <id> --phase holdout
python -m qlab backtest <id> [--phase holdout]
python -m qlab report <id> [--open]
python -m qlab run <id> [--confirm <token> | --sealed-only] [--phase holdout] [--open]   # seal -> backtest -> report -> audit
python -m qlab dashboard | audit | verify | status | plugins
python -m qlab universe <id>                 # data coverage, no performance
python -m qlab models show|apply [--profile budget|balanced|quality|inherit] [--check] [--dry-run]
python -m qlab paper start <id> [--exploratory] [--replay-from DATE]
python -m qlab paper step [<id>] [--bars N] [--until DATE] | status [<id>] | report [<id>] | stop <id>
python -m qlab fetch --source binance_public --symbol BTCUSDT --timeframe 1d   # refresh data, no key
python -m qlab queue add|next [--draft]|list                # plugin command (autopilot)
python -m qlab autopilot status|preflight|policy show|policy seal|seal <id>|memory|redteam <id>|digest|resume
```

Plugins can add CLI commands: `ctx.register("cli", name, obj)` with `help`, `add_arguments(parser)`
and `run(args)`; built-in commands cannot be replaced.

* `run`, `backtest`, `report`, `audit`, `verify`, `status`, `paper` and `models` accept `--brief`:
  at most 1,400 characters, relative paths. Skills always use it.
* `sh scripts/qlab ...` (Windows `scripts\qlab.cmd ...`) runs the same CLI with `.venv`'s Python when it exists.
* Sealing needs `--confirm <token>` from `qlab show` / `qlab new` (the first 10 hex characters of the
  future seal hash), so the sealed spec is exactly the one that was shown. Agents pass it only after
  your explicit yes.
* Windows without `python` on PATH: `py -3 -m qlab ...`; macOS: `python3 -m qlab ...`.

## Model routing and token budget

Python decides every verdict, so droids that only run CLI commands do not need a strong model.
`lab.yaml` → `models:` defines tiers (cheap / mid / strong) and profiles (`budget` default,
`balanced`, `quality`, `inherit`). `python -m qlab models apply --profile quality` rewrites the
`model:` / `reasoningEffort:` frontmatter of every droid deterministically.
Cost notes: [automation.md](automation.md#tokens-and-cost).

## Data

* `data/sample/BTCUSDT_1d.csv`: Binance spot BTC/USDT daily klines (public market data, no key).
* `data/sample/{SPY,TLT,GLD,BTC-USD,EURUSD_X}_1d.csv.gz`: Yahoo Finance daily bars (adjusted) for the
  multi-asset example and tests. Provenance and terms: [data/README.md](../data/README.md).
* Sources: `data.binance_public` (stdlib HTTPS), `data.binance_vision` (public archive, checksum-verified;
  spot + USD-M perps + funding), `data.fred` (keyless, latest revised values), `data.ccxt`
  (`pip install -e .[ccxt]`), `data.yfinance` (`pip install -e .[yfinance]`), `data.csv`. Check each
  provider's terms for your use. See [data-and-execution.md](data-and-execution.md).
