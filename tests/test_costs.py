from datetime import datetime, timedelta, timezone

import pytest

from execution.costs import (compute_fee, funding_payment, funding_times, simulate_fill,
                             sqrt_impact_fraction, walk_book)

FEES = {
    "binance": {"spot": {"maker_bps": 10, "taker_bps": 10}, "perp": {"maker_bps": 2, "taker_bps": 5}},
    "kraken": {"spot": {"maker_bps": 25, "taker_bps": 40}},
    "broker": {"spot": {"maker_bps": 0, "taker_bps": 0, "per_share": 0.005, "min_per_order": 1.0, "sell_regulatory_bps": 0.5}},
    "default": {"spot": {"maker_bps": 10, "taker_bps": 10}},
}
SIM = {"max_participation": None, "impact_coefficient": 0.5, "min_half_spread_bps": {"crypto": 1.0, "stock": 1.0},
       "spread_atr_fraction": 0.02}


def test_fee_maker_taker_and_per_share_min_and_regulatory():
    assert compute_fee(FEES, "kraken", "spot", "maker", "buy", 1, 10_000) == pytest.approx(25.0)
    assert compute_fee(FEES, "kraken", "spot", "taker", "buy", 1, 10_000) == pytest.approx(40.0)
    assert compute_fee(FEES, "binance", "perp", "taker", "buy", 2, 1_000) == pytest.approx(1.0)
    assert compute_fee(FEES, "broker", "spot", "taker", "buy", 100, 50) == pytest.approx(1.0)  # 0.50 -> min 1.00
    assert compute_fee(FEES, "broker", "spot", "taker", "sell", 1000, 50) == pytest.approx(5.0 + 50_000 * 0.5e-4)
    assert compute_fee(FEES, "unknown", "spot", "taker", "buy", 1, 100) == pytest.approx(0.1)  # falls back to default


def test_walk_book_vwap_across_levels():
    asks = [[100.0, 1.0], [101.0, 2.0], [103.0, 5.0]]
    w = walk_book(asks, 2.5)
    assert w["filled"] == pytest.approx(2.5) and w["levels_used"] == 2
    assert w["vwap"] == pytest.approx((100 * 1 + 101 * 1.5) / 2.5)
    assert not w["depth_exhausted"]
    w2 = walk_book(asks, 10)
    assert w2["filled"] == pytest.approx(8) and w2["depth_exhausted"]


def test_book_fill_decomposition_and_partial_by_depth():
    book = {"bids": [[99.0, 3.0], [98.0, 3.0]], "asks": [[101.0, 1.0], [102.0, 1.0]]}
    ctx = {"venue": "binance", "instrument": "spot", "kind": "crypto"}
    f = simulate_fill("X", "buy", 3.0, 100.0, ctx, SIM, FEES, book=book)
    assert f.model == "order_book" and f.qty == pytest.approx(2.0) and f.fill_ratio == pytest.approx(2 / 3)
    assert f.mid == pytest.approx(100.0) and f.price == pytest.approx(101.5)
    assert f.spread_cost == pytest.approx(2.0) and f.impact_cost == pytest.approx(1.0)
    # cash identity: paid = mid*qty + spread + impact + fee
    assert -f.cash_flow() == pytest.approx(f.mid * f.qty + f.spread_cost + f.impact_cost + f.fee)
    s = simulate_fill("X", "sell", 4.0, 100.0, ctx, SIM, FEES, book=book)
    assert s.price == pytest.approx((99 * 3 + 98) / 4) and s.spread_cost == pytest.approx(4.0)
    assert s.cash_flow() == pytest.approx(s.mid * s.qty - s.spread_cost - s.impact_cost - s.fee)


def test_participation_cap_partial_fill():
    ctx = {"venue": "binance", "kind": "crypto", "avg_volume": 100.0, "atr_pct": 0.01, "bars_per_day": 6}
    f = simulate_fill("X", "buy", 50.0, 10.0, ctx, {**SIM, "max_participation": 0.1}, FEES)
    assert f.qty == pytest.approx(10.0) and f.fill_ratio == pytest.approx(0.2) and f.model == "sqrt_impact"


def test_sqrt_impact_formula_and_model_fill():
    assert sqrt_impact_fraction(100, 10_000, 0.02, 0.5) == pytest.approx(0.5 * 0.02 * 0.1)
    assert sqrt_impact_fraction(100, 0, 0.02) == 0.0
    ctx = {"venue": "binance", "kind": "crypto", "avg_volume": 1000.0, "atr_pct": 0.0125, "bars_per_day": 4}
    f = simulate_fill("X", "buy", 40.0, 100.0, ctx, SIM, FEES)
    sigma = 0.0125 / 1.25 * 2  # sqrt(4)
    imp = 0.5 * sigma * (40 / 4000) ** 0.5
    half = max(1e-4, 0.02 * 0.0125)
    assert f.impact_cost == pytest.approx(imp * 100 * 40) and f.spread_cost == pytest.approx(half * 100 * 40)
    assert f.price == pytest.approx(100 * (1 + half + imp))


def test_maker_limit_identity():
    ctx = {"venue": "kraken", "kind": "crypto"}
    f = simulate_fill("X", "buy", 1.0, 100.0, ctx, SIM, FEES, order_type="limit", limit_price=99.5)
    assert f.liquidity == "maker" and f.fee == pytest.approx(99.5 * 0.0025)
    assert -f.cash_flow() == pytest.approx(f.mid * f.qty + f.spread_cost + f.impact_cost + f.fee)


def test_funding_intervals_and_payment():
    start = datetime(2026, 1, 1, 7, 30, tzinfo=timezone.utc)
    t = funding_times(start, start + timedelta(hours=16))
    assert [x.hour for x in t] == [8, 16]
    assert funding_times(datetime(2026, 1, 1, 8, tzinfo=timezone.utc), datetime(2026, 1, 1, 8, tzinfo=timezone.utc)) == []
    assert len(funding_times(start, start + timedelta(days=3))) == 9
    assert funding_payment(2, 50_000, 0.0001, 3) == pytest.approx(30.0)
    assert funding_payment(2, 50_000, -0.0001, 1) == pytest.approx(-10.0)  # long receives when negative
