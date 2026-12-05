"""SMA crossover strategy with an RSI filter.

Rules, evaluated at the close of each bar:

- BUY  when the fast SMA crosses *above* the slow SMA (golden cross)
       AND RSI is below the overbought threshold (default 70).
- SELL when the fast SMA crosses *below* the slow SMA (death cross)
       AND RSI is above the oversold threshold (default 30).
- HOLD otherwise, including a cross that fails the RSI filter.

A "cross" uses the previous bar's SMA relationship vs. today's:
fast was <= slow yesterday and is > slow today (or the inverse for a sell).

These signals are *end-of-bar*. The backtest therefore fills at the *next*
bar's open, so the strategy cannot peek at future prices.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from analysis.indicators import rsi, sma

# Defaults chosen to be reasonably active on daily data without being noise-level.
DEFAULT_FAST = 10
DEFAULT_SLOW = 30
DEFAULT_RSI_PERIOD = 14
DEFAULT_RSI_OVERBOUGHT = 70.0
DEFAULT_RSI_OVERSOLD = 30.0


def generate_signals(
    prices: pd.DataFrame,
    fast: int = DEFAULT_FAST,
    slow: int = DEFAULT_SLOW,
    rsi_period: int = DEFAULT_RSI_PERIOD,
    rsi_overbought: float = DEFAULT_RSI_OVERBOUGHT,
    rsi_oversold: float = DEFAULT_RSI_OVERSOLD,
) -> pd.DataFrame:
    """Return one row per bar with indicator values, an action, and a reason.

    `prices` must contain a `close` column and preferably a `date` column.
    Other OHLCV columns are passed through untouched.
    """
    if "close" not in prices.columns:
        raise ValueError("prices must contain a 'close' column")
    if fast >= slow:
        raise ValueError("fast SMA period must be less than slow SMA period")
    if rsi_oversold >= rsi_overbought:
        raise ValueError("rsi_oversold must be less than rsi_overbought")

    out = prices.copy()
    close = out["close"].astype(float)
    out["sma_fast"] = sma(close, fast)
    out["sma_slow"] = sma(close, slow)
    out["rsi"] = rsi(close, rsi_period)

    prev_fast = out["sma_fast"].shift(1)
    prev_slow = out["sma_slow"].shift(1)
    golden = (prev_fast <= prev_slow) & (out["sma_fast"] > out["sma_slow"])
    death = (prev_fast >= prev_slow) & (out["sma_fast"] < out["sma_slow"])

    rsi_ok_buy = out["rsi"] < rsi_overbought
    rsi_ok_sell = out["rsi"] > rsi_oversold

    action = pd.Series("HOLD", index=out.index)
    reason = pd.Series("", index=out.index)

    buy_mask = golden & rsi_ok_buy & out["sma_fast"].notna() & out["rsi"].notna()
    sell_mask = death & rsi_ok_sell & out["sma_fast"].notna() & out["rsi"].notna()
    buy_blocked = golden & ~rsi_ok_buy & out["sma_fast"].notna() & out["rsi"].notna()
    sell_blocked = death & ~rsi_ok_sell & out["sma_fast"].notna() & out["rsi"].notna()

    action[buy_mask] = "BUY"
    action[sell_mask] = "SELL"

    reason[buy_mask] = (
        f"SMA({fast}) crossed above SMA({slow}) "
        f"and RSI({rsi_period}) is below {rsi_overbought:g} (not overbought)"
    )
    reason[sell_mask] = (
        f"SMA({fast}) crossed below SMA({slow}) "
        f"and RSI({rsi_period}) is above {rsi_oversold:g} (not oversold)"
    )
    reason[buy_blocked] = (
        f"SMA({fast}) crossed above SMA({slow}) but RSI filter blocked the buy "
        f"(RSI >= {rsi_overbought:g}, overbought)"
    )
    reason[sell_blocked] = (
        f"SMA({fast}) crossed below SMA({slow}) but RSI filter blocked the sell "
        f"(RSI <= {rsi_oversold:g}, oversold)"
    )
    # Leave reason blank for ordinary HOLD bars; the CLI / JSON only highlight
    # the latest row and the actual BUY/SELL (and blocked) events.

    out["action"] = action
    out["reason"] = reason
    return out


def strategy_params(
    fast: int = DEFAULT_FAST,
    slow: int = DEFAULT_SLOW,
    rsi_period: int = DEFAULT_RSI_PERIOD,
    rsi_overbought: float = DEFAULT_RSI_OVERBOUGHT,
    rsi_oversold: float = DEFAULT_RSI_OVERSOLD,
) -> dict[str, Any]:
    """Snapshot of the strategy settings, stored in the JSON signal feed."""
    return {
        "name": "sma_crossover_rsi_filter",
        "sma_fast": fast,
        "sma_slow": slow,
        "rsi_period": rsi_period,
        "rsi_overbought": rsi_overbought,
        "rsi_oversold": rsi_oversold,
        "fill_rule": "next_open",
    }
