"""Indicator correctness on small, hand-checked inputs."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from analysis.indicators import bollinger, ema, macd, rsi, sma


def test_sma_known_window():
    close = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0])
    result = sma(close, 3)
    expected = pd.Series([np.nan, np.nan, 2.0, 3.0, 4.0])
    pd.testing.assert_series_equal(result, expected, check_names=False)


def test_ema_sma_seeded_hand_values():
    # period=3, alpha=0.5, seed=mean(1,2,3)=2
    # ema[3] = 0.5*4 + 0.5*2 = 3
    # ema[4] = 0.5*5 + 0.5*3 = 4
    # ema[5] = 0.5*6 + 0.5*4 = 5
    # ema[6] = 0.5*7 + 0.5*5 = 6
    close = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0])
    result = ema(close, 3)
    assert np.isnan(result.iloc[0]) and np.isnan(result.iloc[1])
    np.testing.assert_allclose(
        result.iloc[2:].to_numpy(),
        [2.0, 3.0, 4.0, 5.0, 6.0],
    )


def test_rsi_bounds_on_mixed_series():
    rng = np.random.default_rng(0)
    close = pd.Series(100 + np.cumsum(rng.normal(0, 1, size=80)))
    values = rsi(close, 14).dropna()
    assert not values.empty
    assert values.min() >= 0.0
    assert values.max() <= 100.0


def test_rsi_all_gains_is_100():
    close = pd.Series(np.arange(10.0, 40.0))
    values = rsi(close, 14).dropna()
    assert np.allclose(values, 100.0)


def test_rsi_all_losses_is_0():
    close = pd.Series(np.arange(40.0, 10.0, -1.0))
    values = rsi(close, 14).dropna()
    assert np.allclose(values, 0.0)


def test_rsi_wilder_hand_calculation():
    # prices 10,12,11,13; period=2
    # changes: +2, -1, +2
    # first avg_gain=mean(2,0)=1, avg_loss=mean(0,1)=0.5 -> RSI=100-100/3
    # next avg_gain=(1+2)/2=1.5, avg_loss=(0.5+0)/2=0.25 -> RSI=100-100/7
    close = pd.Series([10.0, 12.0, 11.0, 13.0])
    values = rsi(close, 2)
    assert np.isnan(values.iloc[0]) and np.isnan(values.iloc[1])
    np.testing.assert_allclose(values.iloc[2], 100.0 - 100.0 / 3.0)
    np.testing.assert_allclose(values.iloc[3], 100.0 - 100.0 / 7.0)


def test_macd_has_expected_columns_and_warmup():
    close = pd.Series(np.linspace(100, 120, 60))
    frame = macd(close, fast=12, slow=26, signal=9)
    assert list(frame.columns) == ["macd", "signal", "histogram"]
    # Slow EMA seeds at index 25; signal seeds 8 bars later (index 33).
    assert frame["macd"].iloc[:25].isna().all()
    assert frame["macd"].iloc[25:].notna().all()
    assert frame["signal"].iloc[:33].isna().all()
    assert frame["signal"].iloc[33:].notna().all()
    np.testing.assert_allclose(
        frame["histogram"].iloc[33:].to_numpy(),
        (frame["macd"] - frame["signal"]).iloc[33:].to_numpy(),
    )


def test_bollinger_symmetric_around_sma():
    close = pd.Series([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])
    frame = bollinger(close, period=4, num_std=2.0)
    mid = sma(close, 4)
    pd.testing.assert_series_equal(frame["mid"], mid, check_names=False)
    width_up = (frame["upper"] - frame["mid"]).dropna()
    width_dn = (frame["mid"] - frame["lower"]).dropna()
    pd.testing.assert_series_equal(width_up, width_dn, check_names=False)


def test_rejects_bad_period():
    close = pd.Series([1.0, 2.0, 3.0])
    with pytest.raises(ValueError):
        sma(close, 0)
    with pytest.raises(ValueError):
        ema(close, 0)
    with pytest.raises(ValueError):
        rsi(close, 0)
