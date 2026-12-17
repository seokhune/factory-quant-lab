---
name: report
description: Build the HTML chart report for a hypothesis and refresh the dashboard, then give the paths. Use when the user asks to see the chart, report or dashboard.
---

# Report

1. `sh scripts/qlab report <id> --brief`, or for all hypotheses `sh scripts/qlab dashboard`.
2. Reply with the printed paths; the user opens them. Add `--open` only if the user asks and is on their own desktop (in cloud or headless sessions it only prints the path). Never read the HTML yourself.
