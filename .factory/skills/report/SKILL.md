---
name: report
description: Build and open the HTML chart report for a hypothesis and refresh the lab dashboard. Use when the user asks to see the chart, report or dashboard.
---

# Report

1. One hypothesis: `python -m qlab report <id> --open` -> `reports/<id>/report.html` (candles with trade markers, equity vs buy & hold, drawdown, monthly heatmap, metrics, seal hash, verdict).
2. All hypotheses: `python -m qlab dashboard --open` -> `reports/index.html`.
3. Give the user the path(s). The report opens offline in any browser.
Quote verdicts as shown; the corrected verdict (attempt-aware DSR + Holm) is the one that counts.
