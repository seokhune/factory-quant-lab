---
name: new-hypothesis
description: Start a new pre-registered quant hypothesis from a one-line idea and take it to its first chart (draft -> seal -> backtest -> report). Use when the user types /new-hypothesis or asks to test a trading idea.
---

# New hypothesis -> first chart

Rules: AGENTS.md applies. Python decides verdicts. Never look at results before sealing.

## Commands
Use `python` (on Windows, if `python` is missing use `py -3`; on macOS use `python3`).
If any `python -m qlab` command fails with "No module named qlab", run `python -m pip install -e .` once in the repo root, then continue.

## Steps
1. Pick a new kebab-case id from the idea (check `python -m qlab status`; if the id is already sealed, append `-2`, `-3`, ...).
2. Draft:
   - Idea is the textbook BTC 50/200 SMA crossover -> `python -m qlab new <id> --from examples/btc-sma-50-200.yaml`
   - Otherwise -> `python -m qlab new <id> --title "<title>" --statement "<one falsifiable sentence>" [--strategy NAME --params k=v,...] [--symbols BTCUSDT]`, then edit `hypotheses/<id>.yaml` (universe, period ending before the holdout boundary, costs, metrics, pass_criteria). Use only strategies/metrics/sources from `python -m qlab plugins`. A new strategy = one new file in `strategies/` (docs/extending.md), never a core edit.
3. Show the user a 5-line summary of the draft (statement, data, period, strategy+params, pass criteria) and say: "Sealing now. After sealing, any change is a new attempt." Unless the user objects in that same message, continue.
4. Seal: `python -m qlab seal <id>` -> report the SHA-256 and attempt number.
5. Backtest once: `python -m qlab backtest <id>`.
6. Report: `python -m qlab report <id> --open`.
7. Reply with: the VERDICT line as printed, non-PASS gates, the report path `reports/<id>/report.html` (opened in the browser) and `reports/index.html`, plus "Backtest results are not proof of future performance and not investment advice."

Never: rerun a backtest, edit sealed/ ledger/ results/, change criteria after seeing results, or describe a FAIL/ERROR as a success.
