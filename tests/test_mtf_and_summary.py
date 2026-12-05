import numpy as np
import pandas as pd
import pytest

from analysis.mtf import mtf_analysis, resample_ohlcv
from analysis.summary import composite_score_series, consolidated_summary, label_for
from tests.conftest import ohlcv


def test_resample_1h_to_4h_exact():
    idx = pd.date_range("2026-01-01 00:00", periods=8, freq="1h")
    df = pd.DataFrame({"open": range(1, 9), "high": [x + 0.5 for x in range(1, 9)], "low": [x - 0.5 for x in range(1, 9)],
                       "close": [x + 0.1 for x in range(1, 9)], "volume": [1.0] * 8}, index=idx).astype(float)
    r = resample_ohlcv(df, "4h", kind="crypto")
    assert len(r) == 2 and str(r.index[0]) == "2026-01-01 00:00:00"
    assert r.iloc[0].tolist() == pytest.approx([1, 4.5, 0.5, 4.1, 4.0])
    assert r.iloc[1].tolist() == pytest.approx([5, 8.5, 4.5, 8.1, 4.0])


def test_resample_daily_to_weekly_stock_friday_label():
    df = ohlcv(10, freq="B", start="2024-01-01")  # Mon 1 Jan .. Fri 12 Jan
    w = resample_ohlcv(df, "1w", kind="stock")
    assert [d.day_name() for d in w.index] == ["Friday", "Friday"]
    assert w["volume"].iloc[0] == pytest.approx(df["volume"].iloc[:5].sum())
    assert w["open"].iloc[0] == df["open"].iloc[0] and w["close"].iloc[0] == df["close"].iloc[4]


def test_mtf_agreement_on_strong_uptrend():
    idx = pd.date_range("2026-01-01", periods=24 * 120, freq="1h")
    c = pd.Series(100 * 1.0005 ** np.arange(len(idx)), index=idx)
    df = pd.DataFrame({"open": c.shift(1).fillna(100), "high": c * 1.001, "low": c * 0.999, "close": c, "volume": 1.0})
    m = mtf_analysis(df, "crypto", "1h")
    assert [t["timeframe"] for t in m["timeframes"]] == ["1h", "4h", "1d", "1w"]
    assert m["bias"] == "up" and m["agreement"] == 1.0


def test_consolidated_summary_shape_and_bounds():
    s = consolidated_summary(ohlcv(300), "stock", "1d")
    assert -100 <= s["score"] <= 100
    assert s["label"] == label_for(s["score"])
    assert len(s["votes"]) == 10 and {"rsi", "macd", "obv", "fib", "sr"} <= {v["key"] for v in s["votes"]}
    comp = composite_score_series(ohlcv(300)).dropna()
    assert comp.between(-100, 100).all()


def test_labels():
    assert label_for(50) == "STRONG_BUY" and label_for(20) == "BUY" and label_for(0) == "NEUTRAL"
    assert label_for(-20) == "SELL" and label_for(-45) == "STRONG_SELL"
