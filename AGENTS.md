# AGENTS.md: rules for every agent working in this lab

This repository is a pre-registered quant research lab. Agents draft ideas and run commands;
**Python code enforces the rules and decides every verdict.** Each rule below is also a code gate
(file in brackets), so breaking it produces REFUSED or ERROR, not a quiet success.

## Workflow
`/new-hypothesis` -> draft `hypotheses/<id>.yaml` -> `python -m qlab seal <id>` -> `python -m qlab backtest <id>` -> `python -m qlab report <id>` -> `python -m qlab audit`.
On Windows use `py -3 -m qlab` if `python` is missing; on macOS `python3 -m qlab`.

## Rules
1. **Seal before results.** Hypothesis, universe, period, costs, metrics and pass criteria are sealed with SHA-256 over canonical JSON before any result exists. Sealed files are immutable. Changing anything = a new hypothesis id = another attempt. [`qlab/core/integrity.py: seal, load_sealed`; plugin `gate.seal`]
2. **No reruns.** One run per seal: the seal's run token is consumed once and every attempt is recorded in the hash-chained, append-only `ledger/ledger.jsonl` (`prev_hash` -> `hash`). [`check_run_allowed`, `Ledger`; plugin `gate.ledger`]
3. **Multiple-testing correction.** Every result is deflated with the Deflated Sharpe Ratio using the lab-wide attempt count, and Holm-Bonferroni is applied across hypotheses. The *corrected* verdict is the one that counts. [`qlab/core/stats.py`, `qlab/core/summary.py`; plugin `gate.dsr_holm`]
4. **Holdout stays hidden.** The data loader refuses any bar on/after `lab.holdout_start` unless a valid holdout seal exists for that hypothesis (`--phase holdout`). Do not read raw data files past that date to "peek". [`load_bars_guarded`; plugin `gate.holdout`]
5. **No lookahead / survivorship.** Weights computed at the close of bar t are executed at the open of bar t+1. A causality probe recomputes weights on truncated history and rejects any strategy whose past weights change. Universes must be point-in-time (no symbols chosen with hindsight). Fees and slippage are on by default (10 + 5 bps). [`causality_probe`; `engine.vector`]
6. **Missing stays missing.** Missing values are NaN/None/null, never 0. A metric that cannot be computed is `null` and its criterion is ERROR. [`metrics.core`, `evaluate_criteria`]
7. **Verdict priority ERROR > FAIL > PASS, decided by Python.** Never restate a FAIL or ERROR as success, never compute or override a verdict yourself. [`decide_verdict`, `summary.effective_verdict`]
8. **Required gates.** `seal`, `ledger`, `holdout`, `dsr_holm` must be mounted. If one is missing the run is ERROR; the CLI re-verifies seal and ledger after every run whatever `lab.yaml` says.
9. **Hands off lab state.** Never edit `sealed/`, `ledger/` or `results/` (a PreToolUse hook blocks it; `python -m qlab verify` detects it anyway). Tampering cannot be repaired, only reported.
10. **Honest reporting.** Every report states that backtest returns are hypothetical, not proof of performance, and not investment advice.

## Extending
Add a strategy, data source, metric, gate, reporter or a whole pipeline by dropping one file and listing it in `lab.yaml`. See `docs/extending.md`. Do not edit `qlab/core/` to add features.

## Never
- commit API keys, tokens, personal data or private strategy material
- add live-trading or order-execution code
- change criteria after a result is visible
