"""Out-of-sample split generators used by the validation gate plugins.

* ``walk_forward_splits`` - rolling or anchored train/test windows, test windows never overlap
  and always come after their training window.
* ``purged_kfold_splits`` - K contiguous test folds; training rows whose label window
  ``[i, i + label_horizon]`` overlaps the test fold are purged, and ``embargo_bars`` rows after
  each test fold are dropped too (Lopez de Prado, 2018, ch. 7).

All functions return integer positions so they work on any index.
"""
from __future__ import annotations

from typing import List, Tuple

import numpy as np

Split = Tuple[np.ndarray, np.ndarray]


def walk_forward_splits(n: int, n_splits: int = 5, min_train: int = 252, mode: str = "anchored",
                        train_size: int = 0) -> List[Split]:
    if n_splits < 1 or n <= min_train:
        return []
    test_len = (n - min_train) // n_splits
    if test_len < 2:
        return []
    out = []
    for k in range(n_splits):
        t0 = min_train + k * test_len
        t1 = n if k == n_splits - 1 else t0 + test_len
        if mode == "rolling":
            size = train_size or min_train
            tr = np.arange(max(0, t0 - size), t0)
        else:
            tr = np.arange(0, t0)
        out.append((tr, np.arange(t0, t1)))
    return out


def purged_kfold_splits(n: int, k: int = 5, label_horizon: int = 1, embargo_bars: int = 0) -> List[Split]:
    if k < 2 or n < 2 * k:
        return []
    edges = np.linspace(0, n, k + 1).astype(int)
    idx = np.arange(n)
    out = []
    for f in range(k):
        a, b = edges[f], edges[f + 1]            # test = [a, b)
        test = idx[a:b]
        # purge: label of row i spans [i, i + h]; drop if it overlaps [a, b - 1]
        overlaps = (idx + label_horizon >= a) & (idx <= b - 1)
        embargo = (idx >= b) & (idx < b + embargo_bars)
        train = idx[~overlaps & ~embargo]
        out.append((train, test))
    return out


def leakage(splits: List[Split], label_horizon: int, embargo_bars: int = 0) -> int:
    """Count train rows whose label window touches a test fold or its embargo (should be 0)."""
    bad = 0
    for tr, te in splits:
        if not len(te):
            continue
        a, b = int(te.min()), int(te.max())
        bad += int(np.sum((tr + label_horizon >= a) & (tr <= b)))
        bad += int(np.sum((tr > b) & (tr <= b + embargo_bars)))
    return bad
