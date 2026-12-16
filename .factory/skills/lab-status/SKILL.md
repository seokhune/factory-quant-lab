---
name: lab-status
description: Show what is drafted, sealed, run and reported in the lab, with the next command for each. Use when the user asks for status, progress or what to do next.
---

# Lab status

1. `python -m qlab status` (Windows fallback `py -3 -m qlab ...`, macOS `python3 -m qlab ...`).
2. `python -m qlab plugins` if the user asks what strategies, data sources, metrics or gates exist.
3. Summarize in a short list and suggest the single next command. Mention `reports/index.html` if it exists.
