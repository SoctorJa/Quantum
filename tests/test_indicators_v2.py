"""Phase-2 indicators on small hand-checked inputs."""

import numpy as np
import pandas as pd
import pytest

from analysis import indicators as ind


def test_volume_ma_and_spikes():
    v = pd.Series([10.0] * 5 + [50.0, 10.0])
    assert ind.volume_ma(v, 5).iloc[4] == 10.0
    spikes = ind.volume_spikes(v, period=5, threshold=2.0)
    assert spikes.tolist() == [False] * 5 + [True, False]  # baseline excludes the spike bar itself


def test_obv_known():
    close = pd.Series([10, 11, 10.5, 10.5, 12])
    vol = pd.Series([100, 200, 300, 400, 500])
    assert ind.obv(close, vol).tolist() == [0, 200, -100, -100, 400]


def test_vwap_cumulative_and_rolling():
    h = pd.Series([11.0, 12.0, 13.0]); l = pd.Series([9.0, 10.0, 11.0]); c = pd.Series([10.0, 11.0, 12.0])
    v = pd.Series([1.0, 1.0, 2.0])
    cum = ind.vwap(h, l, c, v, period=None)
    assert cum.tolist() == pytest.approx([10.0, 10.5, (10 + 11 + 24) / 4])
    roll = ind.vwap(h, l, c, v, period=2)
    assert np.isnan(roll.iloc[0]) and roll.iloc[2] == pytest.approx((11 + 24) / 3)


def test_atr_wilder_known():
    # TRs (from bar 1): 2, 2, 4 ; period=2 -> seed mean(2,2)=2, next (2*1+4)/2=3
    h = pd.Series([10.0, 11.0, 12.0, 15.0]); l = pd.Series([9.0, 9.0, 10.0, 11.0]); c = pd.Series([9.5, 10.0, 11.0, 14.0])
    a = ind.atr(h, l, c, period=2)
    assert np.isnan(a.iloc[1])
    assert a.iloc[2] == pytest.approx(2.0) and a.iloc[3] == pytest.approx(3.0)


def test_historical_volatility_constant_growth_is_zero():
    c = pd.Series(100 * 1.01 ** np.arange(40))
    hv = ind.historical_volatility(c, 20)
    assert hv.dropna().abs().max() < 1e-10


def test_fibonacci_up_and_down():
    up = ind.fibonacci_levels(pd.Series([10.0, 12, 20]), pd.Series([0.0, 5, 15]), lookback=3)
    assert up["trend"] == "up" and up["levels"]["0.0%"] == 20 and up["levels"]["100.0%"] == 0
    assert up["levels"]["61.8%"] == pytest.approx(20 - 0.618 * 20)
    down = ind.fibonacci_levels(pd.Series([20.0, 12, 10]), pd.Series([15.0, 5, 0]), lookback=3)
    assert down["trend"] == "down" and down["levels"]["38.2%"] == pytest.approx(0 + 0.382 * 20)


def test_support_resistance_clusters_repeated_levels():
    # Oscillate between ~100 and ~110 so swing points cluster at two levels.
    wave = np.tile(np.concatenate([np.linspace(100, 110, 8), np.linspace(110, 100, 8)]), 6)
    s = pd.Series(wave)
    levels = ind.support_resistance(s + 0.2, s - 0.2, s, window=3, lookback=None)
    prices = [l["price"] for l in levels]
    assert any(abs(p - 99.8) < 0.5 for p in prices) and any(abs(p - 110.2) < 0.5 for p in prices)
    assert all(l["touches"] >= 2 for l in levels)


def test_correlation_matrix_signs():
    idx = pd.date_range("2024-01-01", periods=50)
    rng = np.random.default_rng(1)
    a = pd.Series(100 + np.cumsum(rng.normal(0, 1, 50)), index=idx)
    m = ind.correlation_matrix({"a": a, "b": a * 2, "c": 300 - a}, min_overlap=10)
    assert m.loc["a", "b"] == pytest.approx(1.0)
    assert m.loc["a", "c"] < -0.9
