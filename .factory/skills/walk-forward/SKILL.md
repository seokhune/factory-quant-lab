---
name: walk-forward
description: Add out-of-sample validation (walk-forward, purged + embargoed K-fold CV, PBO) to a hypothesis draft BEFORE sealing. Use for /walk-forward or robustness questions.
---

# Walk-forward and overfitting checks

Validation is part of the seal: add it to a draft, or use a new id.

1. In `hypotheses/<id>.yaml`:
   ```yaml
   validation:
     param_grid: {lookback: [21, 42, 63, 126, 252]}   # every configuration you would consider
     walk_forward: {n_splits: 4, mode: anchored, min_train_bars: 504, min_oos_sharpe: 0.0, min_positive_folds: 0.5}
     purged_cv: {k: 5, label_horizon: 2, embargo_bars: 21, min_mean_sharpe: 0.0}
     pbo: {n_blocks: 16, max_pbo: 0.5}
   ```
   Each configured section becomes a required gate; the grid size feeds the DSR trial count.
2. `sh scripts/qlab show <id> --brief`; STOP and ask for an explicit yes. After it: `sh scripts/qlab run <id> --confirm <token> --brief`.
