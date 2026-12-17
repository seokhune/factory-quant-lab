---
name: new-hypothesis
description: Turn a one-line trading idea into a hypothesis draft and show its full spec for the user's confirmation. Drafting only; it never seals or runs. Use for /new-hypothesis or when the user asks to test a trading idea.
---

# New hypothesis (draft, then stop)

AGENTS.md applies. Commands: `sh scripts/qlab ...` (Windows `scripts\qlab.cmd ...`).

1. New kebab-case id (`sh scripts/qlab status --brief`; if taken, append `-2`, `-3`, ...).
2. Draft: textbook BTC 50/200 SMA -> `sh scripts/qlab new <id> --from examples/btc-sma-50-200.yaml`; otherwise `sh scripts/qlab new <id> --title "..." --statement "<one falsifiable sentence>" [--strategy NAME --params k=v,...]`, then edit `hypotheses/<id>.yaml` and run `sh scripts/qlab show <id> --brief`. Write costs exactly as the user said; if they gave one number ("10 bps"), ask whether it is per side or round trip instead of guessing.
3. STOP here. Reply with the printed SPEC lines unchanged (costs per side and round trip are explicit) and ask: "Seal and run exactly this? Sealing is final." End your turn. Do not seal, backtest or report in this turn.
4. Only after the user's explicit yes in a later message: `sh scripts/qlab run <id> --confirm <token> --brief`, then reply with the printed lines. If they ask for a change: edit the draft, `show` again, ask again (the token changes with every edit).
