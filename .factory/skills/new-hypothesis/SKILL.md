---
name: new-hypothesis
description: Take a one-line trading idea to its first chart (draft -> seal -> backtest -> report -> audit). Use for /new-hypothesis or when the user asks to test a trading idea.
---

# New hypothesis

AGENTS.md applies. Only run `python -m qlab ... --brief`; never open report.html, CSVs, result files or the ledger.

1. New kebab-case id (`python -m qlab status --brief`; if taken, append `-2`, `-3`, ...).
2. Draft: textbook BTC 50/200 SMA -> `python -m qlab new <id> --from examples/btc-sma-50-200.yaml`; otherwise `python -m qlab new <id> --title "..." --statement "<one falsifiable sentence>" [--strategy NAME --params k=v,...]`, then edit `hypotheses/<id>.yaml` (period before the holdout boundary, costs, metrics, pass_criteria). For careful wording, delegate the draft to the `researcher` droid.
3. Show a 5-line summary (statement, data, period, strategy+params, criteria) and say "Sealing now; any later change is a new attempt." Continue unless the user objects in that message.
4. `python -m qlab run <id> --brief --open` (seals, backtests once, writes the report, audits). Or delegate this step to the `backtester` droid.
5. Reply with the printed lines unchanged.
