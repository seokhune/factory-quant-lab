# factory-quant-lab

**A quant research lab you run from chat in the Factory (Droid) desktop app.**
Hypothesis → SHA-256 pre-registration seal → public-data backtest → chart report → audit.
Python enforces the rules and decides every verdict; the model only drafts and runs commands.

English | [한국어](README.ko.md)

## Quick start (about 5 minutes)

```bash
# 1) clone
git clone https://github.com/<owner>/factory-quant-lab.git && cd factory-quant-lab
# 2) install into .venv (Python 3.10+); Windows: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
bash scripts/setup.sh
```

3. Open the `factory-quant-lab` folder in the **Factory desktop app** (Windows or macOS) and trust the folder.
   Cloud droid / Factory web: create an Environment for this repository with `bash scripts/setup.sh`
   as its repository setup script (see [docs/automation.md](docs/automation.md#cloud-sessions-and-environments)).
4. In the chat, type:

   ```
   /new-hypothesis BTC 50/200 SMA crossover
   ```

5. The droid drafts the hypothesis and **stops**: it shows the full spec (universe, period, strategy,
   costs per side and round trip, pass criteria) and a confirmation token, and asks you to confirm.
6. Reply "yes". The droid runs `sh scripts/qlab run <id> --confirm <token> --brief`: it seals the idea,
   backtests it once on the bundled BTC/USDT daily data and writes `reports/<id>/report.html`
   (candles + trade markers, equity, drawdown, monthly heatmap, metrics, seal hash, PASS/FAIL).
   `reports/index.html` lists every hypothesis. Open the files yourself; in cloud sessions only the path is printed.

No API keys, no side windows, no changes to your user settings. Everything lives in this folder.

**v2: multi-asset.** Mix crypto, ETFs, indices, FX and continuous futures in one universe with
explicit calendars, point-in-time FX and membership, a weights-based portfolio engine, walk-forward /
purged-CV / PBO gates and an effective-trials Deflated Sharpe. Try `/new-universe` or
`python -m qlab new my-iv --from examples/multi-inverse-vol.yaml`. See [docs/multi-asset.md](docs/multi-asset.md).

**Paper trading (simulation only).** Sealed hypotheses with a PASS verdict can be forward-tested on
public bars with simulated fills, an append-only paper ledger and live-vs-backtest drift, from chat
(`/paper-start`, `/paper-step`, `/paper-status`) or on a schedule ([docs/automation.md](docs/automation.md)).
There is no broker, no key and no real order anywhere in this repository.

> ⚠️ The SMA crossover is a textbook example to show the workflow, nothing more. Backtest results are
> hypothetical, are not proof of future performance and are **not investment advice**.

## Chat commands (project skills)

| type in chat | runs |
|---|---|
| `/new-hypothesis <idea>` | draft + `qlab show` (spec, costs, token), then **stops for your yes**; after it `qlab run <id> --confirm <token> --brief` (seal → backtest → report → audit) |
| `/seal <id>` | `qlab show <id>`, your yes, then `qlab seal <id> --confirm <token>` |
| `/backtest <id>` | `python -m qlab run <id> --sealed-only --brief` |
| `/report <id>` | `qlab report <id> --brief` (prints paths; `--open` only on your desktop) |
| `/audit` | `python -m qlab verify --brief` + `python -m qlab audit --brief` |
| `/lab-status` | `python -m qlab status --brief` |
| `/new-universe <idea>` | draft a multi-asset universe, check coverage (`python -m qlab universe <id>`) |
| `/walk-forward <id>` | add walk-forward, purged CV and PBO to a draft before sealing |
| `/paper-start <id>` | `python -m qlab paper start <id>` (simulation, PASS only) |
| `/paper-step` | `python -m qlab paper step` (idempotent per bar) + verify + status |
| `/paper-status` | `python -m qlab paper status` / `report` |

Project droids in `.factory/droids/`: `researcher`, `registrar`, `backtester`, `lab-status`, `auditor`
(read-only), `trader` (paper simulation only, no order tools).

**Model routing and token budget.** Python decides every verdict, so the droids that only run CLI
commands do not need a strong model. `lab.yaml` → `models:` defines tiers (cheap / mid / strong) and
profiles (`budget` default, `balanced`, `quality`, `inherit`); `python -m qlab models apply --profile
quality` rewrites the `model:` / `reasoningEffort:` frontmatter of every droid deterministically.
Skills call `qlab ... --brief` (output capped at 1,400 characters) and never open HTML, CSV or ledger
files. Details and cost notes: [docs/automation.md](docs/automation.md#tokens-and-cost).
A project `PreToolUse` hook (`.factory/hooks.json` → `.factory/hooks/guard.py`) blocks edits to
`sealed/`, `ledger/`, `results/` and `paper/`.

## The rules (enforced in code, see [AGENTS.md](AGENTS.md))

1. **Seal before results**: hypothesis, period, costs, metrics and pass criteria are hashed (SHA-256) and frozen. A change is a new hypothesis and counts as an attempt.
2. **No reruns**: one run token per seal, consumed once; every attempt goes into a hash-chained append-only ledger.
3. **Multiple-testing correction**: Deflated Sharpe Ratio with the lab-wide attempt count + Holm across hypotheses.
4. **Hidden holdout**: the loader refuses dates on/after `lab.holdout_start` until the holdout is sealed.
5. **No lookahead**: next-bar-open execution, a causality probe on every strategy, fees + slippage on by default.
6. **Null stays null**: missing data and undefined metrics are NaN/None, never 0.
7. **ERROR > FAIL > PASS**, decided by Python, never by the model.
8. `python -m qlab verify` catches tampering even when the hook is off; CI runs it on every push.
9. **Multi-asset honesty**: closed markets are carried and marked stale, missing bars stay NaN, FX and universe membership are point in time, and validation gates you configure become required.
10. **Paper is not live**: paper sessions are locked to the seal, need a PASS (or an explicit exploratory label), are forward-only and live in a hash-chained ledger. No orders are ever sent.

## CLI

```
python -m qlab new <id> [--from examples/x.yaml] [--strategy sma_cross --params fast=50,slow=200]
python -m qlab show <id>                                       # draft summary (costs explicit) + confirmation token
python -m qlab seal <id> --confirm <token> | seal <id> --phase holdout
python -m qlab backtest <id> [--phase holdout]
python -m qlab report <id> [--open]
python -m qlab run <id> [--confirm <token> | --sealed-only] [--phase holdout] [--open]   # seal -> backtest -> report -> audit
python -m qlab dashboard | audit | verify | status | plugins
python -m qlab universe <id>                                   # data coverage, no performance
python -m qlab models show|apply [--profile budget|balanced|quality|inherit] [--check] [--dry-run]
python -m qlab paper start <id> [--exploratory] [--replay-from DATE]
python -m qlab paper step [<id>] [--bars N] [--until DATE] | status [<id>] | report [<id>] | stop <id>
python -m qlab fetch --source binance_public --symbol BTCUSDT --timeframe 1d   # refresh data, no key
```
`run`, `backtest`, `report`, `audit`, `verify`, `status`, `paper` and `models` accept `--brief`: compact
output (at most 1,400 characters, relative paths) for agents.
`sh scripts/qlab ...` (Windows `scripts\qlab.cmd ...`) runs the same CLI with `.venv`'s Python when it exists.
Sealing from the CLI needs `--confirm <token>` from `qlab show`/`qlab new` (the first 10 hex characters of
the future seal hash), so the sealed spec is exactly the one that was shown; agents pass it only after
your explicit yes.
On Windows use `py -3 -m qlab ...` if `python` is not on PATH; on macOS `python3 -m qlab ...`.

## How to extend

Everything is a plugin. Add a strategy, data source, metric, gate, reporter, engine or even the
whole pipeline by dropping one file and listing it in `lab.yaml`:

```python
# strategies/my_rule.py  ->  lab.yaml: "- strategy.my_rule"
from qlab.strategies.base import Strategy, strategy

@strategy("my_rule")
class MyRule(Strategy):
    defaults = {"lookback": 20}
    def target_weights(self, bars):          # row t may only use data up to the close of t
        c = bars.close
        m = c.rolling(self.params["lookback"]).mean()
        return (c > m).astype(float).where(m.notna()) / len(bars.symbols)
```

Interfaces are multi-asset (`Bars` panel with metadata and point-in-time masks, `DataSource`, `Gate`, calendars). Third-party
plugins can ship as packages via the `qlab.plugins` entry-point group. See
[docs/extending.md](docs/extending.md) and [docs/architecture.md](docs/architecture.md).

## Data

* `data/sample/BTCUSDT_1d.csv`: Binance spot BTC/USDT daily klines (public market data, no key),
  used for offline tests and the example.
* `data/sample/{SPY,TLT,GLD,BTC-USD,EURUSD_X}_1d.csv.gz`: Yahoo Finance daily bars (adjusted) for the
  multi-asset example and tests. Provenance and terms: [data/README.md](data/README.md).
* `data.binance_public` (stdlib HTTPS), `data.ccxt` (`pip install -e .[ccxt]`),
  `data.yfinance` (`pip install -e .[yfinance]`), `data.csv`.
  Check each provider's terms for your use.

## Project layout

```
.factory/        droids, skills, hooks (project scope only)
qlab/core/       context, loader, integrity, stats, summary (not configurable away)
qlab/core/       + align (calendars/FX), universe (PIT membership), validation splits, paper rules
qlab/plugins/    built-in plugins (data, calendars, engines, metrics, gates, pipeline, reports, dashboard, paper)
qlab/strategies/ strategy plugins (textbook: SMA crossover, buy & hold, equal weight, 60/40, inverse vol)
paper/           paper-trading ledger (append-only, hash-chained; simulation only)
hypotheses/      drafts (editable until sealed)
sealed/ ledger/ results/   append-only lab state (commit it: it is your audit trail)
reports/         generated HTML (git-ignored)
docs/            architecture, extending, hardening, multi-asset, automation
```

## Credits

* Plugin architecture inspired by [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)
  ("everything is a plugin") and [Cordis](https://github.com/cordiverse/cordis), both MIT. No code from
  either project is included; this is an independent Python implementation of the idea.
* Charts: [TradingView Lightweight Charts™](https://github.com/tradingview/lightweight-charts) (Apache-2.0, vendored).
* Statistics: Bailey & López de Prado, *The Deflated Sharpe Ratio* (2014); Holm (1979); Bailey, Borwein,
  López de Prado & Zhu, *The Probability of Backtest Overfitting* (2017); López de Prado, *Advances in
  Financial Machine Learning* (2018, purged K-fold).
* Third-party licenses: [THIRD_PARTY.md](THIRD_PARTY.md).

## License

MIT. See [LICENSE](LICENSE). No live trading or order-execution code is included or planned; paper
trading is a local simulation.
