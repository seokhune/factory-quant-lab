# How to extend factory-quant-lab

Everything is a plugin: a Python module with `apply(ctx, config)`. Anything it registers is undone
when it is unmounted. Add one file, list it in `lab.yaml`, done. No edits to `qlab/core/`.

| You want to add | Drop a file in | lab.yaml entry | Register with |
|---|---|---|---|
| a strategy | `strategies/<name>.py` (or `qlab/strategies/<name>.py`) | `strategy.<name>` | `@strategy("<name>")` |
| a data source | `plugins/data_<name>.py` | `data.<name>` | `ctx.register("data", name, DataSource)` |
| a metric | `plugins/metrics_<name>.py` | `metrics.<name>` | `ctx.register("metric", name, fn)` |
| a validation gate | `plugins/gate_<name>.py` | `gate.<name>` | `ctx.register("gate", name, Gate)` |
| a trading calendar | `plugins/calendar_<name>.py` | `calendar.<name>` | `ctx.register("calendar", name, obj_with_sessions)` |
| an engine / reporter / dashboard / pipeline | `plugins/<kind>_<name>.py` | `<kind>.<name>` | `ctx.provide("engine" | "reporter" | "dashboard" | "pipeline", obj)` |
| a CLI command | `plugins/<name>.py` | `<name>` | `ctx.register("cli", name, obj)` (`help`, `add_arguments(parser)`, `run(args)`; see `qlab/plugins/autopilot.py`) |
| a pip-installable plugin | your package | its entry-point name | entry point group `qlab.plugins` |

Check what is mounted with `python -m qlab plugins`.

## Strategy template

```python
# strategies/my_rule.py
import pandas as pd
from qlab.strategies.base import Strategy, strategy


@strategy("my_rule")
class MyRule(Strategy):
    defaults = {"lookback": 20}          # every param must be declared here

    def target_weights(self, bars) -> pd.DataFrame:
        # bars.close / bars.open / bars.field("volume"): DataFrame, index = time, columns = symbols
        # Row t may use data up to and including the close of bar t ONLY.
        # The engine trades it at the open of bar t+1. NaN = no signal (held flat).
        close = bars.close
        signal = close.rolling(self.params["lookback"]).mean()  # replace with your rule
        weights = (close > signal).astype(float).where(signal.notna())
        return weights / len(bars.symbols)  # gross exposure must stay <= risk.max_gross (default 1)
```

Then add `- strategy.my_rule` to `lab.yaml` and use `strategy: {name: my_rule, params: {lookback: 20}}`
in a hypothesis. The causality probe rejects the strategy if any past weight changes when future
bars are removed (for example `shift(-1)`, centred windows, full-sample normalisation).

## Data source template

```python
# plugins/data_myfeed.py
import pandas as pd
from qlab.core.types import DataSource


class MyFeed(DataSource):
    name = "myfeed"
    default_periods_per_year = 252

    def load_symbol(self, symbol, timeframe, start, end, options):
        # return a DataFrame indexed by UTC bar-open timestamps with float columns
        # open, high, low, close, volume. Leave gaps as NaN. Never fill with 0.
        df = pd.read_parquet(options["path"].format(symbol=symbol))
        return df


def apply(ctx, config):
    ctx.register("data", "myfeed", MyFeed(ctx.root, config))
```

The base class aligns several symbols on one index without forward filling (multi-asset ready),
and the lab's guarded loader always clips the holdout and the still-forming last bar.

## Metric template

```python
# plugins/metrics_extra.py
def hit_ratio(returns, c):
    r = returns.dropna()
    return float((r > 0).mean()) if len(r) else None   # undefined -> None, never 0


def apply(ctx, config):
    ctx.register("metric", "hit_ratio", hit_ratio)
```

`c` carries `periods_per_year`, `positions`, `trades` and `turnover`.

## Gate template

```python
# plugins/gate_min_years.py
from qlab.core.types import FAIL, PASS, Gate, GateResult


class MinYears(Gate):
    name = "min_years"

    def __init__(self, years):
        self.years = years

    def after_run(self, ctx, run, result):
        n = run.data_range.get("n_eval_bars", 0) / run.data_range.get("periods_per_year", 365)
        return GateResult(self.name, PASS if n >= self.years else FAIL, f"{n:.1f} years evaluated")


def apply(ctx, config):
    ctx.register("gate", "min_years", MinYears(config.get("years", 3)))
```

```yaml
plugins:
  - gate.min_years
config:
  gate.min_years: {years: 5}
```

Extra gates can only make a verdict stricter: the verdict is ERROR > FAIL > PASS across all gates.
Required gates (`seal`, `ledger`, `holdout`, `dsr_holm`) can be replaced by plugins with the same
gate name, but a run that lacks any of them is recorded as ERROR, and the core re-checks seal and
ledger after every run regardless.

## Events

Subscribe with `ctx.on(event, handler)` (returns a disposer, tracked automatically):
`plugin.mounted`, `plugin.unmounted`, `hypothesis.drafted`, `hypothesis.sealed`, `run.started`,
`run.finished`, `gate.checked`, `verdict.decided`, `report.written`, `dashboard.written`.
`hypothesis.shown` (declared by `ledger.attempts`; `qlab show` / `qlab new` emit it with the
normalised spec) records shown draft variants as attempts.
Declare your own with `ctx.declare_event("x.my_event", required=("key",))`.

```python
# plugins/notify_console.py
def apply(ctx, config):
    ctx.on("verdict.decided", lambda hypothesis_id, phase, verdict: print("verdict", hypothesis_id, verdict))
```

## Packaging a plugin

```toml
[project.entry-points."qlab.plugins"]
my_feed = "my_package.my_feed"   # module exposing apply(ctx, config)
```

List `my_feed` in `lab.yaml`, or set `discover_entry_points: true` to mount every installed one.

## Multi-asset strategies

A multi-asset `bars` carries metadata: `bars.assets[sym].asset_class / currency / calendar`,
and point-in-time masks `bars.mask("member" | "stale" | "missing" | "session")`. Use
`qlab.core.universe.investable(bars)` (member AND priced) to decide which assets may get a weight;
the engine forces non-member weights to 0 anyway. Exclude `stale` rows when estimating volatility
(see `qlab/strategies/inverse_vol.py`). Return target weights per row; the portfolio engine applies
the sealed rebalance schedule, caps and costs.

## Validation gate template

```python
# plugins/gate_my_check.py
from qlab.core.types import ERROR, FAIL, PASS, Gate, GateResult
from qlab.plugins._validation_common import trial_matrix


class MyCheck(Gate):
    name = "my_check"

    def after_run(self, ctx, run, result):
        m = trial_matrix(run)        # eval-window returns of every sealed param_grid config (or None)
        if m is None:
            return GateResult(self.name, ERROR, "no returns")
        ...
        return GateResult(self.name, PASS, "detail")


def apply(ctx, config):
    ctx.register("gate", "my_check", MyCheck())
```

A validation gate is configured by a hypothesis under `validation.<gate name>` (accepted only when
a gate of that name is mounted) and then becomes required for it, like the built-in ones. Add
`validate_spec(self, spec, ctx) -> list[str]` to refuse a bad configuration at seal time (see
`qlab/plugins/gate_originality.py`). The default pipeline also hands gates `run.artifacts["weights"]`,
`["evaluate_weights"]` (weights -> eval-window net returns) and `["benchmark_returns"]`
(see `qlab/plugins/gate_placebo.py`).
