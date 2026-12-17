# Unattended research (autopilot)

Run the lab around the clock without a human in the loop, for example hourly for three weeks, on a
Factory scheduled Automation in a cloud Environment. The autopilot never relaxes a core rule: every
hypothesis is still sealed before its result exists, run once, recorded in the hash-chained ledger
and judged by Python with Deflated Sharpe and Holm over every attempt. What changes is **who may
seal**: instead of your explicit yes for each spec, you approve a **policy** once, and the autopilot
may only seal drafts that are exactly an instance of one of its templates.

Everything that can stop or refuse the autopilot is decided in Python (`qlab/plugins/autopilot.py`,
`qlab/plugins/_autopilot_state.py`). The prompts only tell the agent which commands to run.

## Pieces

| piece | where | written by |
|---|---|---|
| hypothesis queue (backlog with priority and status) | `hypotheses/queue/<id>.yaml` | `qlab queue add`, status by qlab |
| policy (templates the autopilot may seal) | `autopilot/policy.yaml` | **you**, sealed by you in a terminal |
| autopilot ledger: policy seals, auto seals, run outcomes (failure memory), red-team notes, stops | `autopilot/ledger.jsonl` (hash-chained, append-only) | qlab only |
| failure memory, readable | `autopilot/memory.md` (generated) | qlab only |
| stop marker | `autopilot/STOPPED` | qlab only |
| daily digest | `autopilot/digests/<UTC date>.md` | `qlab autopilot digest` |
| red-team auditor | `.factory/droids/redteam.md` (read-only, another model vendor) | — |
| the cycle | `.factory/skills/autopilot/SKILL.md` (`/autopilot`) | — |

The project hook (`.factory/hooks/guard.py`) blocks agent edits to `autopilot/` and
`hypotheses/queue/` as it does for `sealed/`, `ledger/`, `results/` and `paper/`. The hook is a
convenience; the ledger hash chain, the policy seal and `qlab verify` catch edits anyway.

## The rules Python enforces

* **Auto seal = template match.** `qlab autopilot seal <id>` seals only if the draft, after the
  lab's normalisation, is byte-identical (canonical JSON) to a template instance: one of the
  template's `universes`, its `period`, `costs`, `metrics`, `pass_criteria` and `validation`, a
  strategy from `strategies` with at most `max_params` parameters that the strategy declares, and
  nothing else (an extra `portfolio:` or a changed cost is a mismatch). Optional `max_attempts`
  caps auto seals per template. Anything else is `REFUSED` and the queue item is marked `refused`.
  Interactive sealing (`qlab show` → your yes → `--confirm <token>`) is unchanged.
* **The policy is yours.** `qlab autopilot policy seal` records the SHA-256 of `policy.yaml` and of
  `lab.yaml` in the autopilot ledger. It runs only at an interactive terminal (stdin and stdout are
  TTYs, `QLAB_AUTOPILOT` and `CI` unset) and asks you to *type* the token, so a scheduled or agent
  run cannot seal it. If `policy.yaml` or `lab.yaml` changes afterwards, the autopilot stops with
  `tamper` until you seal again. This is a best-effort presence check, not authentication; the
  real record is the policy seal entry and its git history.
* **Daily attempt budget.** `config.autopilot.daily_budget` in `lab.yaml` (covered by the policy
  seal) is the maximum number of in-sample seals per UTC day. Interactive seals count towards it;
  over it, an auto seal is `REFUSED` and preflight stops the autopilot until 00:00 UTC. Set
  `budget_applies_to: all` to refuse interactive seals over the budget as well.
* **Failure memory.** After every in-sample run, qlab appends an outcome entry (id, idea one-liner,
  failed gates and criteria, Sharpe, DSR, max drawdown, trades) to `autopilot/ledger.jsonl` and
  regenerates `autopilot/memory.md`. The researcher droid reads `qlab autopilot memory --brief`
  before drafting, and `qlab queue add` refuses an idea whose universe, strategy, parameters,
  period and costs were already sealed.
* **Red team.** After each run the `redteam` droid (read-only, pinned to a different model vendor
  than the researcher; `qlab autopilot preflight` refuses to run otherwise, including when either
  droid is `inherit`) writes three concrete objections and `AGREE` or `HOLD`. The agent records
  them with `qlab autopilot redteam <id> --stance agree|hold --objection "<category>: <text>"`.
  Python forces `HOLD` when there are fewer than three valid objections (known category, at least
  25 characters, distinct). A note stores the Python verdict next to the stance; nothing in it can
  change a verdict. A `HOLD` (at any time, even after a later `AGREE`) makes `qlab paper start`
  `REFUSED` for that id, and an auto-sealed id without an `AGREE` note cannot start paper trading
  either. Paper trading still needs a corrected PASS.
* **Safety stops** write `autopilot/STOPPED` and a `stop` ledger entry:
  `errors` after `max_consecutive_errors` auto runs in a row ended in ERROR, `budget` (lifted
  automatically at 00:00 UTC), `verify` when `qlab verify` fails, `tamper` when the policy,
  `lab.yaml` or the autopilot ledger changed, or when the marker was deleted while stopped (it is
  restored). Only you can clear a non-budget stop: `qlab autopilot resume` at a terminal, typing
  `RESUME`.

## Commands

```
python -m qlab queue add <id> --idea "<falsifiable sentence>" [--priority 1..9]
                         [--template T --universe U --strategy S --params k=v,k=v]
python -m qlab queue next [--draft]            # --draft writes hypotheses/<id>.yaml from its template
python -m qlab queue list
python -m qlab autopilot policy show|seal      # seal: you, in a terminal
python -m qlab autopilot preflight             # stops/refuses; run first in every cycle
python -m qlab autopilot seal <id>             # the auto path (template match + budget)
python -m qlab autopilot memory [--last N]
python -m qlab autopilot redteam <id> --stance agree|hold --objection "<category>: <text>" (x3)
python -m qlab autopilot status | digest [--date YYYY-MM-DD] | resume
```

All accept `--brief` except `resume`. Objection categories: `lookahead`, `data_snooping`,
`cost_realism`, `regime_dependence`, `survivorship`, `sample_size`, `overfitting`, `liquidity`,
`execution`, `other`. `queue` and `autopilot` are plugin commands: they exist while the
`autopilot` plugin is listed in `lab.yaml` (keep it after `pipeline.default` and `paper.engine`).

## Set up (once, by you)

1. `cp examples/autopilot-policy.yaml autopilot/policy.yaml`, edit the templates (textbook
   baselines only in this public kit), set `config.autopilot` in `lab.yaml`.
2. `python -m qlab autopilot policy show` (problems are listed), then
   `python -m qlab autopilot policy seal` in a terminal and type the token.
3. Fill the queue: `python -m qlab queue add ...` (or ask the researcher droid to).
4. `python -m qlab models apply` keeps `researcher` and `redteam` on different vendors (default:
   `claude-haiku-5-5` vs `gpt-6-luna`; `balanced`/`quality` use `gpt-6.2-sol` for the red team).
   `python -m qlab autopilot preflight` must print `PREFLIGHT OK`.
5. Commit, create the state branch and push it: `git checkout -b lab-state`, `git push origin lab-state`.
   The default branch is never written by the autopilot; review `lab-state` and merge what you
   want. To ship code changes to the autopilot, merge the default branch into `lab-state`
   (re-seal the policy if `lab.yaml` changed).

## The Factory Automation

What the Factory docs say (checked on docs.factory.com, December 2026):
[Custom Automations](https://docs.factory.com/automations/custom) can be scheduled with plain words
or a five-field cron in UTC, run on a Ready **Environment**, and each Environment-backed run starts
on a fresh computer that does not reuse the previous run's working directory
([Run Droids on an Environment](https://docs.factory.com/docs/environments/run-droids)). In a 2026-12 trial a cloud session still saw an older `main`, and custom droids added later were not offered as subagents, so the skill always rebuilds `lab-state` from `origin/main` and stops if `redteam` is missing. That is why
all state lives in git on `lab-state`. The automation's prompt can choose a model and reasoning
level. Factory pauses an automation after five scheduled runs in a row fail. Project skills in
`.factory/skills/` are invoked as `/name` ([Skills](https://docs.factory.com/harness/skills)); the
autopilot skill sets `disable-model-invocation: true`, so it runs only when named. Custom droids pin
`model` per droid ([Custom droids](https://docs.factory.com/harness/subagents)).

Not verified from the docs (check in your workspace before relying on it): that a scheduled run in
an Environment can `git push` with the provisioned credentials (the docs only say runtime
credentials are provisioned and to "push branches or save durable outputs"); that the project
`PreToolUse` hook is active in automation runs; whether a droid `Execute` call has a TTY (the policy
seal and `resume` refuse when `QLAB_AUTOPILOT=1` is set, so set it as an environment variable of
the Environment if your plan offers that, or have the setup script write it into the shell profile).

Suggested settings: frequency `0 * * * *` (hourly, UTC; the daily budget limits seals, not runs),
run on the Environment whose repository setup script is `bash scripts/setup.sh`, a cheap model with
low reasoning (Python decides every number). Prompt:

```
/autopilot
You are running unattended. Follow the skill exactly, one command per call, always with --brief. On REFUSED, STOPPED or any non-zero exit: write the digest, commit and push
lab-state, reply with the printed lines, and end. Never edit sealed/, ledger/, results/, paper/,
autopilot/ or hypotheses/queue/, never use --confirm, never run `qlab autopilot resume` or
`qlab autopilot policy seal`, never start paper trading, never push to the default branch.
```

One cycle seals and runs at most one hypothesis. The seal is committed and pushed **before** the
backtest: if the push is rejected (two runs raced), the run stops without looking at a result, so
no unrecorded attempt exists.

## Reading the results

`python -m qlab autopilot status --brief` on `lab-state` gives stop state, policy, budget, error
streak, queue counts, rejected count and pending red-team notes. Each day's
`autopilot/digests/<date>.md` lists seals, runs (verdict, red-team stance, failed gates) and stops.
The paper-trading GitHub Actions workflow is independent of the autopilot (see
[automation.md](automation.md)); paper sessions are still started by you.

Backtests are hypothetical, not proof of future performance and not investment advice.
