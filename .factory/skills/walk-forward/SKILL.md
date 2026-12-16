---
name: walk-forward
description: Add out-of-sample validation (walk-forward, purged + embargoed K-fold CV, PBO) to a hypothesis BEFORE sealing. Use for /walk-forward or when the user asks how robust a parameter choice is.
---

# Walk-forward and overfitting checks (pre-registered)

Validation is part of the seal. It cannot be added to a sealed hypothesis or run after seeing results: add it to a draft, or create a new id (another attempt).

1. In `hypotheses/<id>.yaml` add:
   ```yaml
   validation:
     param_grid: {lookback: [21, 42, 63, 126, 252]}   # every configuration you would consider
     walk_forward: {n_splits: 4, mode: anchored, min_train_bars: 504, min_oos_sharpe: 0.0, min_positive_folds: 0.5}
     purged_cv: {k: 5, label_horizon: 2, embargo_bars: 21, min_mean_sharpe: 0.0}
     pbo: {n_blocks: 16, max_pbo: 0.5}
   ```
   Every configured section becomes a REQUIRED gate for this hypothesis. The grid size feeds the effective number of trials for the Deflated Sharpe Ratio (lab.dsr_trials).
2. `python -m qlab seal <id>`, `python -m qlab backtest <id>`, `python -m qlab report <id> --open`.
3. Reply with the walk_forward, purged_cv, pbo and dsr_holm gate lines exactly as printed and the report path (folds and PBO are in the report). Never restate a FAIL as success.
