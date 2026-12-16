# AGENTS.md: rules for every agent working in this lab

This repository is a pre-registered quant research lab. Agents draft ideas and run commands;
**Python code enforces the rules and decides every verdict.** Each rule below is also a code gate
(file in brackets), so breaking it produces REFUSED or ERROR, not a quiet success.

## Workflow
`/new-hypothesis` (or `/new-universe` for several assets) -> draft `hypotheses/<id>.yaml` (optionally `/walk-forward`) -> `python -m qlab seal <id>` -> `python -m qlab backtest <id>` -> `python -m qlab report <id>` -> `python -m qlab audit`.
Paper trading (simulation only): `python -m qlab paper start <id>` -> `python -m qlab paper step` (daily, idempotent) -> `python -m qlab paper status`.
On Windows use `py -3 -m qlab` if `python` is missing; on macOS `python3 -m qlab`.

## Rules
1. **Seal before results.** Hypothesis, universe, period, costs, metrics and pass criteria are sealed with SHA-256 over canonical JSON before any result exists. Sealed files are immutable. Changing anything = a new hypothesis id = another attempt. [`qlab/core/integrity.py: seal, load_sealed`; plugin `gate.seal`]
2. **No reruns.** One run per seal: the seal's run token is consumed once and every attempt is recorded in the hash-chained, append-only `ledger/ledger.jsonl` (`prev_hash` -> `hash`). [`check_run_allowed`, `Ledger`; plugin `gate.ledger`]
3. **Multiple-testing correction.** Every result is deflated with the Deflated Sharpe Ratio using the lab-wide attempt count, and Holm-Bonferroni is applied across hypotheses. The *corrected* verdict is the one that counts. [`qlab/core/stats.py`, `qlab/core/summary.py`; plugin `gate.dsr_holm`]
4. **Holdout stays hidden.** The data loader refuses any bar on/after `lab.holdout_start` unless a valid holdout seal exists for that hypothesis (`--phase holdout`). Do not read raw data files past that date to "peek". [`load_bars_guarded`; plugin `gate.holdout`]
5. **No lookahead / survivorship.** Weights computed at the close of bar t are executed at the open of bar t+1. A causality probe recomputes weights on truncated history and rejects any strategy whose past weights change. Universes must be point-in-time (no symbols chosen with hindsight). Fees and slippage are on by default (10 + 5 bps). [`causality_probe`; `engine.vector`]
6. **Missing stays missing.** Missing values are NaN/None/null, never 0. A metric that cannot be computed is `null` and its criterion is ERROR. [`metrics.core`, `evaluate_criteria`]
7. **Verdict priority ERROR > FAIL > PASS, decided by Python.** Never restate a FAIL or ERROR as success, never compute or override a verdict yourself. [`decide_verdict`, `summary.effective_verdict`]
8. **Required gates.** `seal`, `ledger`, `holdout`, `dsr_holm` must be mounted. Multi-asset universes also require `universe_pit`, and every validation gate a hypothesis configures (`walk_forward`, `purged_cv`, `pbo`) is required for it. If one is missing the run is ERROR; the CLI re-verifies seal and ledger after every run whatever `lab.yaml` says. [`required_gates_for`, `post_run_verify`]
9. **Hands off lab state.** Never edit `sealed/`, `ledger/`, `results/` or `paper/` (a PreToolUse hook blocks it; `python -m qlab verify` detects it anyway). Tampering cannot be repaired, only reported.
10. **Honest reporting.** Every report states that backtest returns are hypothetical, not proof of performance, and not investment advice.
11. **Multi-asset data.** Every asset declares source, asset class, quote currency and calendar; FX is converted with point-in-time rates; closed-market days are carried and marked stale, missing bars stay NaN, nothing is carried across the holdout boundary; a survivorship rule (membership file or a sealed `static` reason) is mandatory. [`qlab/core/align.py`, `qlab/core/universe.py`; gate `universe_pit`]
12. **Validation and trials.** Walk-forward, purged + embargoed K-fold and PBO are decided in Python by gate plugins from sealed settings. The DSR uses the effective number of trials per `lab.dsr_trials` and always reports the raw count too. [`qlab/core/validation.py`, `stats.pbo_cscv`, `stats.effective_trials`]
13. **Paper trading is a simulation.** Only a sealed hypothesis with a corrected PASS can start as `validated`; a non-PASS one only with an explicit `--exploratory` label (shown separately); ERROR never. Sessions are locked to the seal hash, live sessions are forward-only, replay needs an opened holdout, steps are idempotent per bar and recorded in the hash-chained `paper/ledger.jsonl`. [`qlab/core/paper.py`; plugins `paper.engine`, `paper.feed`]
14. **Textbook strategies only.** Built-in strategies are baselines (equal weight, 60/40, fixed weights, inverse volatility, SMA crossover, buy & hold). Do not add proprietary signals to this public kit.

## Extending
Add a strategy, data source, metric, gate, reporter or a whole pipeline by dropping one file and listing it in `lab.yaml`. See `docs/extending.md`. Do not edit `qlab/core/` to add features.

## Never
- commit API keys, tokens, personal data or private strategy material
- add live-trading, broker, exchange-account or order-execution code, or ask for exchange/broker keys
- describe paper (simulated) results as achievable live performance
- change criteria after a result is visible
