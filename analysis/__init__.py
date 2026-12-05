"""Analysis module: indicators, signals, and a long-only backtest.

This is phase 1 of the personal trading system. It reads OHLCV data from a
CSV file, computes technical indicators, emits BUY/SELL/HOLD signals, and
writes a signal feed (CSV + JSON) for the future trading module to consume.
"""

from analysis.indicators import bollinger, ema, macd, rsi, sma
from analysis.signals import generate_signals
from analysis.backtest import backtest

__all__ = [
    "sma",
    "ema",
    "rsi",
    "macd",
    "bollinger",
    "generate_signals",
    "backtest",
]
