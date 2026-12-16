# Your plugins

Drop `<kind>_<name>.py` here (for example `data_myfeed.py`, `metrics_extra.py`, `gate_min_years.py`)
with an `apply(ctx, config)` function, then add `- <kind>.<name>` to `lab.yaml`.
See docs/extending.md for templates.
