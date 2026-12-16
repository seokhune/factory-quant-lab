"""Strategy base class and decorator registry.

A strategy turns aligned bars into *target weights*: a DataFrame indexed like
``bars.index`` with one column per symbol. The weight on row t may only use
information available at the close of bar t; the engine executes it at the
open of bar t+1. NaN weight means "no signal" and is held as flat.
"""
from __future__ import annotations

import sys
from typing import Any, Dict, Type

import pandas as pd

from qlab.core.types import Bars


class Strategy:
    name: str = "base"
    defaults: Dict[str, Any] = {}

    def __init__(self, **params: Any) -> None:
        unknown = set(params) - set(self.defaults)
        if unknown:
            raise ValueError(f"{self.name}: unknown params {sorted(unknown)}")
        self.params = {**self.defaults, **params}

    def target_weights(self, bars: Bars) -> pd.DataFrame:  # pragma: no cover - interface
        raise NotImplementedError


def strategy(name: str):
    """Class decorator: names the strategy and makes its module a plugin."""

    def deco(cls: Type[Strategy]) -> Type[Strategy]:
        cls.name = name
        mod = sys.modules[cls.__module__]
        lst = getattr(mod, "__qlab_strategies__", None)
        if lst is None:
            lst = []
            setattr(mod, "__qlab_strategies__", lst)
        lst.append(cls)
        return cls

    return deco


def as_plugin(*classes: Type[Strategy]):
    def apply(ctx, config):
        for cls in classes:
            ctx.register("strategy", cls.name, cls)

    return apply
