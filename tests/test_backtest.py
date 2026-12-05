"""Backtest metrics on tiny constructed books — numbers must be exact."""

from __future__ import annotations

import pandas as pd
import pytest

from analysis.backtest import backtest


def _book(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows)


def test_single_round_trip_without_fees():
    # Signal on bar 0 (BUY) fills at bar 1 open=100.
    # Signal on bar 2 (SELL) fills at bar 3 open=110.
    # Cash 10_000 -> 100 shares; sell for 11_000; return +10%.
    signals = _book(
        [
            {"date": "d0", "open": 99, "close": 99, "action": "BUY"},
            {"date": "d1", "open": 100, "close": 101, "action": "HOLD"},
            {"date": "d2", "open": 105, "close": 108, "action": "SELL"},
            {"date": "d3", "open": 110, "close": 109, "action": "HOLD"},
        ]
    )
    result = backtest(signals, initial_cash=10_000.0, fee_bps=0.0)
    metrics = result["metrics"]
    trades = result["trades"]
    assert metrics["n_trades"] == 1
    assert metrics["win_rate"] == 1.0
    assert not metrics["open_position"]
    assert trades.iloc[0]["shares"] == pytest.approx(100.0)
    assert trades.iloc[0]["pnl"] == pytest.approx(1_000.0)
    assert metrics["total_return"] == pytest.approx(0.10)
    assert metrics["final_equity"] == pytest.approx(11_000.0)
    # After the sell, equity stays at 11_000 (no open shares).
    assert result["equity_curve"]["equity"].iloc[-1] == pytest.approx(11_000.0)


def test_fees_are_charged_on_both_sides():
    signals = _book(
        [
            {"date": "d0", "open": 99, "close": 99, "action": "BUY"},
            {"date": "d1", "open": 100, "close": 100, "action": "HOLD"},
            {"date": "d2", "open": 100, "close": 100, "action": "SELL"},
            {"date": "d3", "open": 110, "close": 110, "action": "HOLD"},
        ]
    )
    # 100 bps = 1% per side. Buy: fee 100, spend 9_900, shares=99.
    # Sell at 110: gross 10_890, exit fee 108.90, proceeds 10_781.10
    result = backtest(signals, initial_cash=10_000.0, fee_bps=100.0)
    trade = result["trades"].iloc[0]
    assert trade["shares"] == pytest.approx(99.0)
    assert trade["fees"] == pytest.approx(100.0 + 108.90)
    assert result["metrics"]["final_equity"] == pytest.approx(10_781.10)
    assert result["metrics"]["total_return"] == pytest.approx(10_781.10 / 10_000.0 - 1.0)


def test_all_hold_does_nothing():
    signals = _book(
        [
            {"date": "d0", "open": 100, "close": 100, "action": "HOLD"},
            {"date": "d1", "open": 110, "close": 110, "action": "HOLD"},
            {"date": "d2", "open": 90, "close": 90, "action": "HOLD"},
        ]
    )
    result = backtest(signals, initial_cash=5_000.0, fee_bps=10.0)
    assert result["metrics"]["n_trades"] == 0
    assert result["metrics"]["total_return"] == pytest.approx(0.0)
    assert result["metrics"]["max_drawdown"] == pytest.approx(0.0)
    assert result["metrics"]["final_equity"] == pytest.approx(5_000.0)
    # Buy-and-hold still moves with price (100 -> 90) after an entry fee.
    assert result["metrics"]["buy_hold_return"] < 0


def test_metrics_are_sane_on_a_trending_book():
    # A long winner: buy early, never sell, mark to a higher close.
    n = 20
    rows = []
    for i in range(n):
        px = 100.0 + i
        action = "BUY" if i == 0 else "HOLD"
        rows.append({"date": f"d{i}", "open": px, "close": px, "action": action})
    result = backtest(_book(rows), initial_cash=10_000.0, fee_bps=0.0)
    m = result["metrics"]
    assert m["n_trades"] == 0  # position still open, no completed round trip
    assert m["open_position"] is True
    assert 0 < m["total_return"] < 1  # 100 -> 119 is a 19% move, all-in
    assert 0 <= m["max_drawdown"] < 1
    assert m["final_equity"] > m["initial_cash"]
    assert -1 < m["buy_hold_return"] < 2


def test_sell_while_flat_is_ignored():
    signals = _book(
        [
            {"date": "d0", "open": 100, "close": 100, "action": "SELL"},
            {"date": "d1", "open": 90, "close": 90, "action": "HOLD"},
        ]
    )
    result = backtest(signals, initial_cash=1_000.0, fee_bps=0.0)
    assert result["metrics"]["n_trades"] == 0
    assert result["metrics"]["final_equity"] == pytest.approx(1_000.0)


def test_rejects_bad_inputs():
    signals = _book([{"date": "d0", "open": 1, "close": 1, "action": "HOLD"}])
    with pytest.raises(ValueError):
        backtest(signals, initial_cash=0)
    with pytest.raises(ValueError):
        backtest(signals, fee_bps=-1)
