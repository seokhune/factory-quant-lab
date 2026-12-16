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
| `data.csv`, `data.binance_public`, `data.ccxt`, `data.yfinance` | data sources (`DataSource`) |
| `engine.vector` | service `engine` (pandas/numpy, next-bar-open execution, costs) |
| `strategy.sma_cross`, `strategy.buy_and_hold` | strategies (textbook example + baseline) |
| `metrics.core` | 15 metrics (None when undefined) |
| `gate.seal`, `gate.ledger`, `gate.holdout`, `gate.dsr_holm` | required validation gates |
| `pipeline.default` | service `pipeline`: draft, seal, run, report |
| `report.html` | service `reporter`: per-hypothesis HTML |
| `dashboard` | service `dashboard`: `reports/index.html` |

## Run flow (pipeline.default)

```
check_run_allowed ─► load_sealed ─► gates.before_run ─► run.started
  ─► load_bars_guarded (holdout clip, no partial bar, NaN kept)
  ─► causality_probe(strategy)  ─► engine.run ─► metrics
  ─► gates.after_run (holdout range, DSR with attempt count)
  ─► post_run_verify (core) ─► evaluate_criteria ─► decide_verdict (ERROR > FAIL > PASS)
  ─► write_result (read-only files) ─► record_run (ledger, token consumed) ─► run.finished, verdict.decided
```

## What is *not* a plugin, and why

`qlab/core/integrity.py`, `stats.py` and `summary.py` are plain libraries. Plugins call them, and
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
| `results/<id>/<phase>/` | `qlab backtest` | no (hashes in ledger) |
| `reports/` | `qlab report`, `qlab audit` | regenerated, git-ignored |

Commit `hypotheses/`, `sealed/`, `ledger/` and `results/` to keep a public audit trail.

## Statistics

* Sharpe is computed per period; annualised with `periods_per_year` from the data source.
* PSR(SR*) = Φ((SR − SR*)·√(T−1) / √(1 − γ₃·SR + (γ₄−1)/4·SR²)).
* DSR = PSR(SR₀) with SR₀ = √V·((1−γ)Φ⁻¹(1−1/N) + γΦ⁻¹(1−1/(N·e))), N = all sealed in-sample
  attempts, V = variance of recorded trial Sharpes floored at 1/(T−1).
* Holm step-down over p = 1 − PSR(0) of every hypothesis with an in-sample result, at `lab.alpha`.
* Corrected PASS requires raw PASS, Holm rejection, and DSR (with the current N) ≥ `dsr_threshold`.
