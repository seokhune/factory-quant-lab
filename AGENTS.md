# AGENTS.md (rules for every agent in this lab)

Pre-registered quant research lab. Agents draft and run commands; **Python enforces every rule and decides every verdict.** Each rule is also a code gate, so breaking it yields REFUSED or ERROR.

## Commands
- Run qlab as `sh scripts/qlab <cmd>` (Windows `scripts\qlab.cmd <cmd>`); it uses `.venv` when present. "No module named pandas/qlab" -> `bash scripts/setup.sh` once (Windows `scripts\setup.ps1`).
- Research: draft (`/new-hypothesis`, `/new-universe`, `/walk-forward`) -> `qlab show <id> --brief` -> **stop, show the SPEC, get the user's explicit yes** -> `qlab run <id> --confirm <token> --brief` (seal -> backtest -> report -> audit).
- Paper (simulation only): `qlab paper start|step|status <id> --brief`.
- Use `--brief` and read only command output. Never open `reports/**/*.html`, CSVs, `results/`, `ledger/` or `paper/` files. Do not use `--open` in cloud/headless sessions; give the path.

## Rules
1. **Confirm, then seal before results.** Sealing needs the `--confirm` token from `qlab show`, passed only after the user's explicit yes to that exact spec. Universe, period, costs, metrics, criteria and validation are SHA-256 sealed before any result. Sealed files are immutable; any change is a new id and a new attempt. [`integrity.seal`, gate `seal`]
2. **One run per seal**, recorded in the hash-chained append-only `ledger/ledger.jsonl`. No reruns. [`check_run_allowed`, gate `ledger`]
3. **Corrected verdict counts.** Deflated Sharpe with the lab-wide (effective) trial count, Holm across hypotheses. Every draft variant shown and every exploratory look is recorded in `ledger/attempts.jsonl` and raises N. [`stats.py`, `summary.py`, gate `dsr_holm`, `ledger.attempts`]
4. **Holdout stays hidden** until its own seal (`--phase holdout`); do not read raw data past `lab.holdout_start`. [`load_bars_guarded`, gate `holdout`]
5. **No lookahead or survivorship.** Weights at close t trade at open t+1; a causality probe rejects strategies whose past weights change; universes are point in time; costs are on by default. [`causality_probe`, `align.py`, `universe.py`, gate `universe_pit`]
6. **Missing stays missing** (NaN/null, never 0); an uncomputable metric makes its criterion ERROR.
7. **ERROR > FAIL > PASS, decided by Python.** Never restate a FAIL/ERROR as success or compute a verdict yourself.
8. **Required gates** (`seal`, `ledger`, `holdout`, `dsr_holm`, plus `universe_pit` and any configured validation gate) must be mounted or the run is ERROR. [`required_gates_for`, `post_run_verify`]
9. **Hands off lab state.** Never edit `sealed/`, `ledger/`, `results/`, `paper/`, `autopilot/`, `hypotheses/queue/` (a hook blocks it; `qlab verify` detects it). Tampering is reported, never repaired.
10. **Paper is a simulation.** Corrected PASS only (or an explicit `--exploratory` label), locked to the seal, forward-only, hash-chained `paper/ledger.jsonl`. [`core/paper.py`]
11. **Honest reporting.** Backtests are hypothetical, not proof of performance, not investment advice; paper results are not live performance.

12. **Unattended:** seal only via `qlab autopilot seal` (sealed policy); read `qlab autopilot memory --brief` before drafting. docs/automation-unattended.md

## Never
- add live-trading, broker, exchange-account or order code, or ask for keys
- commit secrets, personal data or proprietary strategies (built-in strategies are textbook baselines only)
- edit `qlab/core/` to add features: drop a plugin file and list it in `lab.yaml` (docs/extending.md)
