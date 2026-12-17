---
name: autopilot
description: One unattended research cycle for a scheduled Automation - preflight, draft the next queued idea from its sealed template, auto seal, run once, red-team audit, failure memory, digest, push lab state. Use only when an Automation prompt invokes /autopilot.
disable-model-invocation: true
---

# Autopilot cycle (unattended)

AGENTS.md applies. Run each command on its own (no `&&`, `;` or pipes). Python decides everything; on any REFUSED, STOPPED or non-zero exit, go to step 8 and end.

1. `git fetch origin`. If `origin/lab-state` exists: `git checkout -B lab-state origin/lab-state`, then `git merge --no-edit origin/main`; else `git checkout -B lab-state origin/main`. Never use the local main (may be stale).
2. `bash scripts/setup.sh` only if `sh scripts/qlab status --brief` says a module is missing.
3. `sh scripts/qlab autopilot preflight --brief`.
4. `sh scripts/qlab queue next --draft --brief`. "QUEUE EMPTY" -> step 8.
5. `sh scripts/qlab autopilot seal <id> --brief`. Then lock the attempt before seeing any result: `git add -A`, `git commit -m "autopilot: seal <id>"`, `git push origin lab-state`. If the push is rejected, stop here without running (another run raced you).
6. `sh scripts/qlab run <id> --sealed-only --brief` (one run; Python records the outcome and the failure memory).
7. Task tool with subagent_type `redteam` (not offered -> step 8). Delegate with the id and the printed run lines. Copy its 3 objections and stance verbatim into `sh scripts/qlab autopilot redteam <id> --stance <agree|hold> --objection "<category>: <text>"` (repeat `--objection` 3 times). Never write objections yourself.
8. `sh scripts/qlab autopilot digest --brief`, then `git add -A`, `git commit -m "autopilot: <id or stop> <UTC date>"`, `git push origin lab-state`.
9. Reply with the printed lines only (preflight, verdict, red-team stance, digest path).

Never: edit sealed/, ledger/, results/, paper/, autopilot/ or hypotheses/queue/; seal with a confirm token; start paper trading; resume a stop; push to the default branch.
