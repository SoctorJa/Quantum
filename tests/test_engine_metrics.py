import numpy as np
import pandas as pd
import pytest

from analysis.engine import _trades, bar_returns, metrics_from_returns, run_strategy
from analysis.strategies import STRATEGIES
from tests.conftest import ohlcv


def test_sharpe_sortino_known_series():
    r = pd.Series([0.01, -0.01, 0.02, 0.0])
    m = metrics_from_returns(r, ppy=252)
    mean, sd = r.mean(), r.std(ddof=1)
    assert m["sharpe"] == pytest.approx(mean / sd * np.sqrt(252))
    dd = np.sqrt(np.mean(np.minimum(r, 0) ** 2))
    assert m["sortino"] == pytest.approx(mean / dd * np.sqrt(252))
    eq = (1 + r).cumprod()
    assert m["total_return"] == pytest.approx(eq.iloc[-1] - 1)
    assert m["max_drawdown"] == pytest.approx(0.01)


def test_profit_factor_and_win_rate_known_trades():
    m = metrics_from_returns(pd.Series([0.0] * 10), 252, trades=[0.10, -0.05, 0.05])
    assert m["profit_factor"] == pytest.approx(3.0)
    assert m["win_rate"] == pytest.approx(2 / 3) and m["trades"] == 3


def test_bar_returns_next_open_fill_and_fees():
    df = pd.DataFrame({"open": [100, 100, 110, 121, 130.0], "close": [100, 105, 115, 120, 128.0]})
    target = pd.Series([1, 1, 0, 0, 0.0])  # long decided at bar0 close, exit decided at bar2 close
    r, pos = bar_returns(df, target, fee_bps=0)
    assert pos.tolist() == [0, 1, 1, 0, 0]
    assert r.tolist() == pytest.approx([0, 0.05, 115 / 105 - 1, 121 / 115 - 1, 0])
    assert _trades(r, pos) == [pytest.approx(121 / 100 - 1)]
    r_fee, _ = bar_returns(df, target, fee_bps=100)
    assert r_fee.iloc[1] == pytest.approx(0.05 - 0.01) and r_fee.iloc[3] == pytest.approx(121 / 115 - 1 - 0.01)


def test_every_strategy_runs_with_sane_metrics():
    df = ohlcv(400)
    for s in STRATEGIES:
        m = run_strategy(df, s, "stock", "1d", 10)
        assert 0 <= m["max_drawdown"] <= 1
        assert m["exposure"] is None or 0 <= m["exposure"] <= 1
        assert m["win_rate"] is None or 0 <= m["win_rate"] <= 1
