# Automation (optional)

Everything in this lab runs from chat or the CLI. Automation is optional and only ever runs the
same commands. Paper trading is a **simulation**: no broker, no exchange keys, no real orders.
Nothing below needs a secret.

Idempotency is the safety net for every scheduler: `python -m qlab paper step` writes one ledger
entry per new complete bar and does nothing for a bar it already processed, so a duplicate or late
run is harmless. `python -m qlab verify` checks the research ledger, seals, results and the paper
ledger; a scheduled run should stop if it fails.

## What a daily run does

```
python -m qlab verify          # stop if anything was tampered with
python -m qlab paper step      # every active session, each new complete bar once
python -m qlab paper status    # bars, return, Sharpe so far vs in-sample, max DD, tracking error
```

Outputs: `paper/ledger.jsonl` (append-only, hash-chained, commit it), `reports/paper/<id>.html`
and the paper section of `reports/index.html`.

**Data freshness.** The paper feed reads through the hypothesis' own data plugins. A universe
whose assets use `yfinance`, `binance_public` or `ccxt` pulls the latest public bars by itself.
A `csv` universe only sees new bars after the CSVs are refreshed, e.g.
`python -m qlab fetch --source yfinance --symbol SPY --out data/sample/SPY_1d.csv.gz`.
Each paper step stores the prices it used (`bar_sha256`); if a provider later revises a bar,
the shadow backtest differs and the tracking error shows it.

## Cloud sessions and environments

A fresh cloud computer starts without numpy, pandas or PyYAML, so the first `qlab` command fails
with "No module named pandas" (the CLI now says to run the setup script). Fix it once per
environment:

* **Factory Environment:** add this repository and put `bash scripts/setup.sh` in its **repository
  setup script** (per [Create an Environment](https://docs.factory.com/environments/create),
  repository scripts run with Bash in the repository directory after the global setup, and stop on
  failures). The script creates `.venv`, installs the lab with `pip install -e ".[dev]"`, runs
  `qlab verify` and is safe to run again. Scheduled automations and droids that run on that
  Environment start with the lab installed.
* **Anywhere else:** run `bash scripts/setup.sh` once (Windows:
  `powershell -ExecutionPolicy Bypass -File scripts\setup.ps1`). Images without the `venv` module fall
  back to a user-site install.

Skills and droids call `sh scripts/qlab ...` (Windows `scripts\qlab.cmd ...`), which uses
`.venv`'s Python when it exists and the system Python otherwise. In cloud and other headless
sessions `--open` never starts a browser; it prints the report path instead (also forced by
`CI` or `QLAB_NO_BROWSER=1`).

## (a) Factory Automations / Workstreams

In the Factory app, open this repository and create a scheduled automation (Automations or a
Workstream with a schedule, whichever your plan offers), for example daily at 23:00 your time on
weekdays, with this prompt:

```
/paper-step
Use --brief on every qlab command and read nothing else.
Then, if any session reports a tracking error above 1% a year or `python -m qlab verify` is not OK,
summarise it in one line. Do not edit any file under sealed/, ledger/, results/ or paper/.
```

Pick the cheapest model in the automation's model control (or `cheapest`, see
[Tokens and cost](#tokens-and-cost)); the run only executes CLI commands and Python decides every
number. Use the `trader` droid if you want the run restricted to `Read`, `LS` and `Execute`. The project
hook still blocks edits to `sealed/`, `ledger/`, `results/` and `paper/`. Check Factory's own
documentation for the exact scheduling UI and which plans include it; nothing in this repository
depends on it.

## (b) GitHub Actions (keyless cron), disabled by default

`.github/workflows/paper.yml` runs on weekdays at 22:30 UTC and on manual dispatch, but **only if
the repository variable `QLAB_PAPER_ENABLED` is `true`**:

1. Start a session locally and push it: `python -m qlab paper start <id>`, commit `paper/`.
2. GitHub → Settings → Secrets and variables → Actions → **Variables**: add
   `QLAB_PAPER_ENABLED = true`. Optional: `QLAB_PAPER_BRANCH` (default `paper-trading`) and
   `QLAB_PAPER_FETCH` (space separated `source:symbol:path`, refreshed before each step).
3. The job installs the lab, verifies, steps, verifies again and pushes `paper/`, refreshed data
   and `reports/paper/` to the paper branch with the built-in `GITHUB_TOKEN`. No other secret is
   read. The default branch is never written.

To stop: set the variable to anything else, or `python -m qlab paper stop <id>`.

## (c) Local cron / Windows Task Scheduler

macOS / Linux (`crontab -e`), weekdays 23:05 local time:

```
5 23 * * 1-5 cd /path/to/factory-quant-lab && python3 -m qlab verify && python3 -m qlab paper step >> paper/cron.log 2>&1
```

Windows (PowerShell, once):

```powershell
$a = New-ScheduledTaskAction -Execute "py" -Argument "-3 -m qlab paper step" -WorkingDirectory "C:\path\to\factory-quant-lab"
$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 11:05pm
Register-ScheduledTask -TaskName "qlab-paper-step" -Action $a -Trigger $t
```

`paper/cron.log` is not part of the hash chain; add it to `.gitignore` if you do not want it.

## Nightly research runs

For unattended *research* (queue → auto seal inside a human-sealed policy → run → red team →
failure memory, around the clock) see [automation-unattended.md](automation-unattended.md).

Backtests are one-shot by design (one run per seal), so there is nothing to "re-run nightly".
What can be scheduled is `python -m qlab audit` (corrected verdicts get stricter as attempts
grow) and `python -m qlab verify`, which CI already runs on every push.

## Tokens and cost

Every number and verdict in this lab is computed by Python, so model spend is pure overhead: the
model only has to pick the right command and relay a few lines. The kit is built to keep that
overhead small.

### 1. Route droids by job weight

Factory credits are charged per model with a multiplier listed on
[Available Models](https://docs.factory.com/models). Each custom droid can pin its own `model` and
`reasoningEffort` in its frontmatter, or use `inherit` to follow the parent session
([Custom droids](https://docs.factory.com/harness/subagents): `model` is `inherit` or a public model
ID; `reasoningEffort` is `low` / `medium` / `high` and is ignored with `inherit`).

| droid | job | `budget` (default) | `balanced` | `quality` |
|---|---|---|---|---|
| registrar, backtester, trader, lab-status | run one `qlab` command, relay its lines | cheap | cheap | cheap |
| auditor | read `reports/audit.json`, explain | cheap | mid | mid |
| researcher | word a falsifiable hypothesis | cheap | mid | strong |

Tiers live in `lab.yaml` → `models.tiers` (defaults: cheap `claude-haiku-5-5` at 0.04×, mid
`claude-sonnet-5-5` at 0.8×, strong `claude-opus-5-5` at 1.6×, multipliers as listed on the models
page in December 2026).

> **Example only, not a recommendation and not kept up to date.** The cheapest models shown in the
> Factory model picker on 2026-12-17 were Claude Haiku 5.5 and GPT-6 Luna (0.04×), GLM-5.3-Flash and
> MiniMax M3.1 Flash (0.06×); Claude Opus 5.5 was 1.6×. Picker names are display names: before
> putting one in a tier, copy its **Model ID** from [Available Models](https://docs.factory.com/models)
> (for example `claude-haiku-5-5`, `gpt-6-luna`, `glm-5.3-flash`, `minimax-m3.1-flash`,
> `claude-opus-5-5` on that date) and check it still appears in `/model`. Multipliers and promotions
> change.

The cheap droids were exercised end to end on a Factory cloud droid with Claude Haiku 5.5: the five
skills were recognised, Python returned the verdict, and a second run was refused.

Switch profiles with:

```
python -m qlab models show --profile quality      # what would change
python -m qlab models apply --profile quality     # rewrite model:/reasoningEffort: in .factory/droids/*.md
python -m qlab models apply --check               # CI-style: exit 1 if droids differ from lab.yaml's profile
```

Only those two frontmatter lines change; prompts and tool lists are left byte for byte, and the same
profile always produces the same files. `inherit` is a profile too: every droid then follows the
parent session's model (and, when the parent passes a complexity tier, the Light / Medium / Heavy
routing in `/settings` → Subagents, per the custom droids page).

Notes, all from the Factory docs:

* A droid pinned to a model your organisation blocks, or to a retired ID, does **not** fall back to
  the parent model; the Task call errors unless a `modelFallbacks` entry exists. If that happens,
  edit the tier in `lab.yaml` to a model listed in `/model` and re-apply, or use `--profile inherit`.
* Bring-your-own-key models: put the exact `custom:` ID shown under Custom Models in
  `droid exec --help` in a tier, e.g. `{model: "custom:My-Model-0"}`
  ([Custom Models (BYOK)](https://docs.factory.com/model-independence/byok)). The shorthand only
  resolves if it is the model's listed ID.
* Skills have no model field ([Skills](https://docs.factory.com/harness/skills)); a skill runs on the
  session's model. To run a step on the cheap tier, delegate it to a droid (the skills say which).
* This kit cannot verify that a model ID still exists offline; `qlab models show` warns when a
  configured ID is not in its snapshot of the models page. Check `/model` after changing tiers.

### 2. Read a few hundred tokens, not files

* `--brief` on `run`, `backtest`, `report`, `audit`, `verify`, `status`, `paper` and `models` prints
  only the verdict, the non-PASS gates/criteria, one metrics line, relative paths and the audit row,
  hard-capped at 1,400 characters (tested). A typical `qlab run <id> --brief` is about 600
  characters.
* Skills and droids are told never to open `report.html`, CSVs, `result.json` or ledgers. The HTML is
  for the human (`--open` shows it in the browser without the model reading it).
* `AGENTS.md` is loaded into the main session **and every droid**, so it was cut to the rules and
  the commands (about 2.9k characters); detail lives in `docs/`. Skills are a few lines each and
  load only when invoked.

### 3. One turn per hypothesis

`qlab run <id> --confirm <token> --brief` = seal → backtest once → report → audit, in one command,
so a single cheap droid turn does the whole flow once the user has approved the spec. The token
comes from `qlab show <id>` (first 10 hex of the future seal hash): without it, or after the draft
changed, sealing is REFUSED. `--sealed-only` runs an already sealed hypothesis and never seals. All
integrity rules still apply: a second `run` is REFUSED (one run per seal) and writes nothing.

### 4. Scheduled paper step on the budget model

Factory Automations let you pick a model and reasoning level per automation; if left unset, runs
use the default model. Through the automation tools, the model can also be `cheapest` (the
available built-in model with the lowest multiplier)
([Custom Automations](https://docs.factory.com/automations/custom)). Suggested setup:

* Trigger: scheduled, e.g. `0 14 * * 1-5` (cron is UTC; plain-language times are converted to a
  fixed UTC schedule and do not follow daylight saving).
* Model: the cheap tier (or `cheapest`), reasoning low.
* Instructions: the `/paper-step` prompt above. With `--brief`, one run reads roughly three short
  outputs (`verify`, `paper step`, `paper status`), so token use stays flat as the ledger grows.

GitHub Actions and local cron (sections b and c) use no model at all and cost no credits.
