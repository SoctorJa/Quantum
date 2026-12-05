"""Backtest strategies. Each returns a 0/1 *target* position decided at the
close of each bar (long-only). The engine applies it from the next bar's open."""

from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd

from analysis import indicators as ind
from analysis.summary import composite_score_series


def _hysteresis(enter: pd.Series, exit_: pd.Series) -> pd.Series:
    """Stateful long/flat: go long on `enter`, flat on `exit_`."""
    pos = np.zeros(len(enter))
    state = 0
    e, x = enter.fillna(False).to_numpy(), exit_.fillna(False).to_numpy()
    for i in range(len(pos)):
        if state == 0 and e[i]:
            state = 1
        elif state == 1 and x[i]:
            state = 0
        pos[i] = state
    return pd.Series(pos, index=enter.index)


def sma_cross(df: pd.DataFrame, fast: int = 20, slow: int = 50) -> pd.Series:
    f, s = ind.sma(df["close"], fast), ind.sma(df["close"], slow)
    return (f > s).astype(float).where(s.notna(), 0.0)


def rsi_mean_reversion(df: pd.DataFrame, period: int = 14, low: float = 30, exit_level: float = 55) -> pd.Series:
    r = ind.rsi(df["close"], period)
    return _hysteresis(r < low, r > exit_level)


def macd_trend(df: pd.DataFrame) -> pd.Series:
    h = ind.macd(df["close"])["histogram"]
    return (h > 0).astype(float).where(h.notna(), 0.0)


def bollinger_breakout(df: pd.DataFrame, period: int = 20, num_std: float = 2.0) -> pd.Series:
    bb = ind.bollinger(df["close"], period, num_std)
    return _hysteresis(df["close"] > bb["upper"], df["close"] < bb["mid"])


def composite(df: pd.DataFrame, enter: float = 25.0, exit_level: float = -10.0) -> pd.Series:
    s = composite_score_series(df)
    return _hysteresis(s >= enter, s <= exit_level)


STRATEGIES: dict[str, tuple[str, Callable[[pd.DataFrame], pd.Series]]] = {
    "sma_cross": ("均线交叉 SMA20/50", sma_cross),
    "rsi_reversion": ("RSI 均值回归 (30→55)", rsi_mean_reversion),
    "macd": ("MACD 趋势", macd_trend),
    "bollinger_breakout": ("布林带突破", bollinger_breakout),
    "composite": ("综合评分", composite),
}
