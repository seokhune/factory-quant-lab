# factory-quant-lab

**A quant research lab you run from chat in Factory, where the model can't cheat.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](pyproject.toml)
[![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF.svg?logo=githubactions&logoColor=white)](../../actions/workflows/ci.yml)
[![Tests: 107 passing](https://img.shields.io/badge/tests-107%20passing-brightgreen.svg)](tests)
[![Paper trading only](https://img.shields.io/badge/live%20orders-none-lightgrey.svg)](#disclaimer)

English | [한국어](README.ko.md)

Type a trading idea in the Factory chat. A droid drafts it as a falsifiable hypothesis, shows you the
exact spec and costs, and waits for your yes. Then the spec is SHA-256 sealed, backtested **once** on
public data, run through integrity and overfitting gates, and written up as an interactive chart
report. Python enforces every rule and decides every verdict; the model only drafts and runs
commands. Ideas that pass can be forward-tested in a paper-trading simulation. No API keys, no broker.

![Demo: seal, verdict report, dashboard, paper trading](docs/images/demo.gif)

```mermaid
flowchart LR
  H[Hypothesis<br/>draft] -->|your yes| S[Seal<br/>SHA-256]
  S --> B[Backtest<br/>once]
  B --> G[Gates<br/>DSR · PBO · CV · WF]
  G --> R[Report<br/>PASS / FAIL]
  R -->|PASS| P[Paper<br/>simulation]
```

## Why I built this

[Guildmas](https://x.com/FactoryAI) is how I got into Factory. Right after, I hit a real problem: I'm about to leave for
military basic training, in the middle of a quant and economics research project whose framework and direction were
already set. While figuring out what to do with it, I found Factory Workstreams and decided to run an experiment:
**how far can fully autonomous research go while I can't see it or step in at all?**

An unattended agent is exactly the setup where research quietly goes wrong: reruns until something passes, peeking at
the holdout, criteria edited after the fact. So this kit puts the discipline in code, not in the prompt.

### Mistakes I made, now rules in code

Every rule here comes from something that went wrong in my own research before this kit existed.

| What went wrong | What the kit enforces now |
|---|---|
| Tried hundreds of variants; a good Sharpe turned out to be luck | Every attempt, failed or crashed, goes in the ledger. Deflated Sharpe + Holm raise the bar with each one |
| Tweaked criteria and reran until something passed | Spec is sealed before any result. One run per seal; a change is a new, counted hypothesis |
| Used today's asset list for the past (survivorship) | Point-in-time membership required; non-members get weight 0 (gate `universe_pit`) |
| Peeked at the holdout "just once" | Loader refuses holdout dates until the holdout has its own seal |
| A crashed run or silent fallback looked like a result | ERROR > FAIL > PASS. ERROR is never a conclusion |
| Zero-cost backtests looked amazing | Zero fees + slippage is rejected unless explicitly allowed |
| Great in-sample, collapsed out of sample | Walk-forward, purged CV and PBO gates |
| Ideas that only looked good after the fact | Labelled `exploratory`, shown separately, never counted as validated |
| Couldn't reproduce an old number | Data files are SHA-256 hashed into every result |

## Roadmap: learning in public

While the autonomous run goes on, I'll log the difficulties and failure modes that come up (where the agent got stuck,
which guardrails it pushed against, what broke without supervision) and turn them into rules, tests and docs here.
Whatever can be shared will be open-sourced in this repo. Private research ideas, strategies and results stay private.

- [x] Pre-registration seals, hash-chained ledger, hidden holdout, overfitting gates
- [x] Multi-asset portfolios and paper-trading simulation
- [x] End-to-end run in Factory web (cloud session)
- [ ] Post-run report: problems found during the unattended run, and the fixes
- [ ] Intraday bars and futures roll support
- [ ] Windows / macOS desktop app verification

## 60-second quickstart in the Factory app

1. Open this repository in Factory (desktop app, or Factory web with a cloud Environment whose
   setup script is `bash scripts/setup.sh`). Locally, run `bash scripts/setup.sh` once
   (Windows: `powershell -ExecutionPolicy Bypass -File scripts\setup.ps1`).
2. In the chat: `/new-hypothesis BTC 50/200 SMA crossover` → read the spec → confirm.
3. `/seal <id>` → `/backtest <id>` → `/report <id>`. (Replying "yes" to step 2 does all three in one go.)

```text
you   › /new-hypothesis BTC 50/200 SMA crossover
droid › SPEC btc-sma-50-200 (draft, not sealed)
          period: 2018-01-01 .. 2023-12-31  (holdout from 2024-01-01 stays locked)
          costs: 15 bps per side; full round trip = 30 bps
          pass criteria: sharpe >= 0.5; max_drawdown >= -0.6; n_trades >= 3
          confirm: 733e039859
        Seal and run exactly this? Sealing is final.
you   › /seal btc-sma-50-200 — yes
droid › SEALED btc-sma-50-200  sha256 733e0398…  attempt 1
you   › /backtest btc-sma-50-200
droid › VERDICT btc-sma-50-200 (insample): FAIL   (decided by Python)
          gate dsr_holm FAIL: DSR 0.937 vs 0.95
you   › /report btc-sma-50-200
droid › Report: reports/btc-sma-50-200/report.html  Dashboard: reports/index.html
```

Tested end to end in Factory web (cloud session) on a 0.04× model, December 2026.
The textbook crossover fails here, which is the point: the lab reports it honestly.

## Features

| | |
|---|---|
| **Multi-asset** | crypto, ETFs, indices, FX and continuous futures in one universe; trading calendars, point-in-time FX and membership, weights-based portfolio engine |
| **Data & execution** | Binance public archive (spot, USD-M perps, funding; checksum-verified) with a delisted-inclusive listing ledger, keyless FRED with a PIT warning, opt-in LEAN-style fees, slippage, limit/stop fills and funding ([docs](docs/data-and-execution.md)) |
| **Integrity gates** | seal, hash-chained ledger, hidden holdout, causality probe, required-gates check; `qlab verify` in CI |
| **Validation** | Deflated Sharpe with lab-wide effective trials (every shown draft variant counts) and its evaporation curve, Holm across hypotheses, walk-forward, purged K-fold CV, PBO (CSCV), circular-shift placebo, SPA / Reality Check / StepM, originality (duplicate + complexity cap) gates, Brier / ECE for probability forecasts |
| **Reports** | candles with trade markers, equity vs benchmark, drawdown, weights, monthly heatmap, seal hash, verdict; a lab-wide dashboard; optional QuantStats tear sheet |
| **Paper trading** | forward-only simulation on public bars, simulated fills, hash-chained paper ledger, live-vs-backtest drift; no orders ever |
| **Unattended autopilot** | hypothesis queue, failure memory, daily attempt budget, auto seal only inside a human-sealed policy, cross-vendor read-only red team whose HOLD blocks paper, safety stops; runs as a scheduled Factory Automation ([docs](docs/automation-unattended.md)) |
| **Model routing** | per-droid model profiles (`budget` default, `balanced`, `quality`), `--brief` output capped at 1,400 characters |
| **Plugins** | strategies, data sources, metrics, gates, reporters, engines, even the pipeline: one file + one line in `lab.yaml` |

<table>
<tr>
<td width="50%"><img src="docs/images/dashboard.png" alt="Lab dashboard"><br><sub>Dashboard: every hypothesis, raw vs corrected verdict</sub></td>
<td width="50%"><img src="docs/images/paper.png" alt="Paper trading report"><br><sub>Paper trading: simulated NAV vs shadow backtest</sub></td>
</tr>
</table>

![BTC candles with entry and exit markers](docs/images/candles.png)

## Why it can't cheat

* **Seal hash.** Universe, period, costs, metrics and pass criteria are SHA-256 sealed before any
  result exists. Sealing needs a token that only matches the spec you were shown.
* **Hash-chained ledger.** Every attempt is appended to a hash chain; edits anywhere break it and
  `qlab verify` (also in CI) catches it, even with the hook off.
* **Hidden holdout.** The loader refuses dates past `holdout_start` until the holdout has its own seal.
* **No reruns.** One run token per seal. A change is a new hypothesis and counts as another attempt,
  which raises the bar for every result (Deflated Sharpe + Holm).
* **Python decides.** ERROR > FAIL > PASS comes from code against sealed criteria. A hook blocks edits
  to `sealed/`, `ledger/`, `results/` and `paper/`.

<details>
<summary><b>Advanced docs</b></summary>

* [Docs index](docs/README.md)
* [Commands: chat and CLI reference](docs/commands.md)
* [Architecture](docs/architecture.md) · [Extending (plugins)](docs/extending.md)
* [Multi-asset and validation gates](docs/multi-asset.md)
* [Automation, cloud Environments, tokens and cost](docs/automation.md)
* [Unattended research (autopilot)](docs/automation-unattended.md)
* [Hardening](docs/hardening.md) · [Agent rules (AGENTS.md)](AGENTS.md) · [Data provenance](data/README.md)

</details>

## Project structure

```
.factory/      droids, skills, hook (project scope only)
qlab/          core (integrity, stats, loader, alignment), plugins, strategies
examples/      textbook hypotheses and universes
hypotheses/    drafts (editable until sealed)
sealed/ ledger/ results/ paper/   append-only lab state (your audit trail)
docs/          guides and screenshots
scripts/       setup and the qlab wrapper
tests/         offline test suite
```

## Disclaimer

The included strategies are textbook examples that show the workflow, nothing more. Backtest and
paper results are hypothetical, are not proof of future performance and are **not investment
advice**. There is no broker, no key and no live-order code in this repository.

## Credits and license

Plugin design inspired by [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) and
[Cordis](https://github.com/cordiverse/cordis) (independent implementation, no code included).
Charts: [TradingView Lightweight Charts™](https://github.com/tradingview/lightweight-charts) (Apache-2.0).
Statistics: Bailey & López de Prado (DSR, 2014), Holm (1979), Bailey et al. (PBO, 2017),
López de Prado (purged K-fold, 2018). See [THIRD_PARTY.md](THIRD_PARTY.md).

MIT. See [LICENSE](LICENSE).
