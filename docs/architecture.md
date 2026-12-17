# Architecture

factory-quant-lab borrows one idea from DeepSeek Harness (`dsh`) and the Cordis framework it is
built on (both MIT): **everything is a plugin**. This is an independent, small Python
implementation; no code from those projects is included.

```
lab.yaml ──► loader ──► Context ─┬─ services   ctx.provide("pipeline" | "engine" | "reporter" | "dashboard", impl)
                                 ├─ registries ctx.register("data" | "strategy" | "metric" | "gate", name, obj)
                                 └─ event bus  ctx.on / ctx.emit  (typed: required payload keys)
```

* **Context** (`qlab/core/context.py`): a service registry, named registries and a typed event bus.
  Every `provide`, `register`, `on` and `declare_event` made while a plugin's `apply` runs returns
  a disposer and is recorded against that plugin; `ctx.unmount(name)` unwinds it last-in, first-out.
  A failed `apply` is rolled back.
* **Loader** (`qlab/core/loader.py`): mounts the entries of `lab.yaml` in order. A name resolves to
  a built-in module, then a file in the lab (`strategies/`, `plugins/`), then an installed entry
  point in group `qlab.plugins`. A strategy file with only `@strategy` classes is a plugin too.
* **Built-in plugins** (`qlab/plugins/`, `qlab/strategies/`):

| plugin | provides |
|---|---|
| `data.csv`, `data.binance_public`, `data.binance_vision`, `data.fred`, `data.ccxt`, `data.yfinance` | data sources (`DataSource`) |
| `calendar.builtin` | registry `calendar`: nyse, fx_24_5, crypto_24_7, weekdays |
| `engine.vector` | service `engine` (single-asset v1 path, next-bar-open execution, costs) |
| `engine.portfolio` | service `portfolio_engine` (multi-asset weights, rebalancing, per-class costs, caps, vol target, cash) |
| `execution.lean` | registry `execution_model`: opt-in maker/taker fees, volume-share slippage, limit/stop fills, perpetual funding |
| `report.quantstats` | optional QuantStats tear sheet after each report (skipped if not installed) |
| `strategy.sma_cross`, `strategy.buy_and_hold`, `strategy.equal_weight`, `strategy.fixed_weights`, `strategy.inverse_vol` | textbook strategies (`sixty_forty`, `naive_risk_parity` included) |
| `metrics.core` | 16 metrics (None when undefined) |
| `gate.seal`, `gate.ledger`, `gate.holdout`, `gate.dsr_holm` | required validation gates |
| `gate.universe_pit` | required for multi-asset universes |
| `gate.walk_forward`, `gate.purged_cv`, `gate.pbo` | required when the sealed hypothesis configures them |
| `pipeline.default` | service `pipeline`: draft, seal, run, report |
| `report.html` | service `reporter`: per-hypothesis HTML (single- and multi-asset) |
| `dashboard` | service `dashboard`: `reports/index.html` (+ asset-class coverage, paper section) |
| `paper.feed`, `paper.engine`, `report.paper` | services `paper_feed`, `paper_engine`, `paper_reporter` (simulation only) |

## Run flow (pipeline.default)

```
check_run_allowed ─► load_sealed ─► gates.before_run ─► run.started
  ─► load_bars_guarded (holdout clip, no partial bar, NaN kept)
  ─► causality_probe(strategy)  ─► engine.run ─► metrics
  ─► gates.after_run (holdout range, DSR with attempt count)
  ─► post_run_verify (core) ─► evaluate_criteria ─► decide_verdict (ERROR > FAIL > PASS)
  ─► write_result (read-only files) ─► record_run (ledger, token consumed) ─► run.finished, verdict.decided
```

Multi-asset runs: `load_bars_guarded` dispatches to `universe.build_panel` (each asset clipped
before alignment, as-of join on the grid, FX to base, membership/stale/missing/session masks),
the strategy goes through the same causality probe, `engine.portfolio` produces returns and
per-asset detail (weights, contributions, costs, financing, prices), and validation gates read the
returns of every `param_grid` configuration through `run.artifacts["evaluate"]`. Extra result
files (`weights.csv`, `trials.csv`, ...) are hashed into `result.json` and checked by `verify`.

Paper: `paper start` → `core.paper.eligibility` (sealed, run, corrected PASS or explicit
exploratory) → `paper_start` entry. `paper step` → `check_seal_lock` → `paper.feed` bars →
for each new complete bar: earn, fill pending at the public bar with sealed costs, decide on
the sealed schedule → `paper_step` entry. Drift = paper returns vs `engine.portfolio` over the
same bars.

## What is *not* a plugin, and why

`qlab/core/integrity.py`, `stats.py`, `summary.py`, `align.py`, `universe.py`, `validation.py` and
`paper.py` are plain libraries. Plugins call them, and
the CLI calls them again after the pipeline returns. This is deliberate: the lab's value is that
its integrity cannot be configured away.

* `python -m qlab backtest` re-verifies the whole lab and downgrades the verdict to ERROR if the
  ledger record is missing, any required gate did not run, or anything was tampered with.
* `summary.effective_verdict` (used by dashboard and audit) treats a run without all required
  gates, or with tampered files, as ERROR, whatever the pipeline wrote.
* Replacing `pipeline.default` is allowed; skipping the ledger then shows up as
  "results without ledger run record" in `python -m qlab verify`.

## Lab state on disk

| path | written by | mutable? |
|---|---|---|
| `hypotheses/<id>.yaml` | you / researcher droid | yes, until sealed |
| `sealed/<id>/<phase>.json` | `qlab seal` | no (read-only file, hash in ledger) |
| `ledger/ledger.jsonl` | `qlab seal`, `qlab backtest` | append-only, hash-chained |
| `results/<id>/<phase>/` | `qlab backtest` | no (hashes in ledger; extra CSVs hashed in result.json) |
| `paper/ledger.jsonl` | `qlab paper start/step/stop` | append-only, hash-chained, checked by `verify` |
| `reports/` | `qlab report`, `qlab audit` | regenerated, git-ignored |

Commit `hypotheses/`, `sealed/`, `ledger/` and `results/` to keep a public audit trail.

## Statistics

* Sharpe is computed per period; annualised with `periods_per_year` from the data source.
* PSR(SR*) = Φ((SR − SR*)·√(T−1) / √(1 − γ₃·SR + (γ₄−1)/4·SR²)).
* DSR = PSR(SR₀) with SR₀ = √V·((1−γ)Φ⁻¹(1−1/N) + γΦ⁻¹(1−1/(N·e))), N = trials per `lab.dsr_trials`
  (raw attempts, attempts + effective grid trials, or correlation-clustered lab trials),
  V = variance of recorded trial Sharpes floored at 1/(T−1).
* PBO by CSCV: S blocks, all C(S, S/2) splits, logit of the OOS rank of the IS-best configuration.
* Holm step-down over p = 1 − PSR(0) of every hypothesis with an in-sample result, at `lab.alpha`.
* Corrected PASS requires raw PASS, Holm rejection, and DSR (with the current N) ≥ `dsr_threshold`.
