"""Crossover + RSI filter on constructed price series."""

from __future__ import annotations

import numpy as np
import pandas as pd

from analysis.signals import generate_signals


def _prices(closes: list[float]) -> pd.DataFrame:
    n = len(closes)
    return pd.DataFrame(
        {
            "date": pd.bdate_range("2024-01-02", periods=n).strftime("%Y-%m-%d"),
            "open": closes,
            "high": closes,
            "low": closes,
            "close": closes,
            "volume": 1_000,
        }
    )


def test_golden_and_death_cross_emit_buy_and_sell():
    # Mild downtrend (fast below slow), then a moderate rally (golden cross),
    # then a moderate drop (death cross). RSI caps are wide open so this
    # test only checks the crossover, not the filter (see the block test).
    decline = list(np.linspace(110.0, 100.0, 12))
    rally = list(np.linspace(100.0, 112.0, 16))
    drop = list(np.linspace(112.0, 95.0, 16))
    frame = generate_signals(
        _prices(decline + rally + drop),
        fast=3,
        slow=5,
        rsi_period=5,
        rsi_overbought=100.0,
        rsi_oversold=0.0,
    )

    buys = frame[frame["action"] == "BUY"]
    sells = frame[frame["action"] == "SELL"]
    assert len(buys) >= 1, "expected a golden-cross BUY on the rally"
    assert len(sells) >= 1, "expected a death-cross SELL on the drop"
    assert buys.index[0] < sells.index[0]
    assert "crossed above" in buys.iloc[0]["reason"]
    assert "crossed below" in sells.iloc[0]["reason"]


def test_hold_when_there_is_no_cross():
    # Strictly rising series: after warmup the fast SMA stays above the slow
    # SMA, so there is at most the initial golden cross, then HOLDs.
    frame = generate_signals(
        _prices(list(np.linspace(50, 100, 40))),
        fast=3,
        slow=8,
        rsi_period=5,
    )
    after_first_buy = frame[frame["action"] != "HOLD"]
    # Only BUY (the first cross) should appear; no death cross in an uptrend.
    assert set(after_first_buy["action"].unique()) <= {"BUY"}
    assert (frame["action"] == "HOLD").sum() > 20


def test_rsi_filter_can_block_a_buy():
    # A very sharp squeeze higher will push RSI to 100 and can block a
    # golden cross if the overbought cap is set extremely low.
    closes = [100.0] * 10 + list(np.linspace(100.0, 180.0, 8))
    blocked = generate_signals(
        _prices(closes),
        fast=3,
        slow=5,
        rsi_period=3,
        rsi_overbought=10.0,  # almost any RSI fails this cap
        rsi_oversold=0.0,
    )
    assert (blocked["action"] == "BUY").sum() == 0
    assert blocked["reason"].str.contains("RSI filter blocked the buy").any()
