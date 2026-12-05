"""Transaction-cost model for high-fidelity paper fills.

Every fill is decomposed against a reference mid price so that

    cash_flow = mid * qty  +/-  (spread + impact + fee)

and therefore, per round trip, gross P&L - costs == net P&L exactly.

Models (recorded per fill in `model`):
- "order_book": walk the live CCXT order book; VWAP across levels.
    spread = |best - mid| * qty, impact = |vwap - best| * qty.
- "sqrt_impact": no book. half-spread = max(min_half_spread_bps, spread_atr_fraction * ATR%),
    impact fraction = Y * sigma_daily * sqrt(qty / ADV)  (square-root law).
- "maker_limit": limit order assumed filled at its limit price as maker
    (no spread/impact, maker fee). Optimistic: ignores queue position.
- "manual": a user-logged trade at the user's price; only the fee is modelled.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_yaml(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_fees(path: str | Path | None = None) -> dict[str, Any]:
    return load_yaml(path or ROOT / "config" / "fees.yaml")


def fee_rates(fees: dict[str, Any], venue: str, instrument: str = "spot") -> dict[str, float]:
    sched = fees.get(venue) or fees.get("default") or {}
    inst = sched.get(instrument) or sched.get("spot") or fees.get("default", {}).get("spot", {})
    return {
        "maker_bps": float(inst.get("maker_bps", 10)),
        "taker_bps": float(inst.get("taker_bps", 10)),
        "per_share": float(inst.get("per_share", 0.0)),
        "min_per_order": float(inst.get("min_per_order", 0.0)),
        "sell_regulatory_bps": float(inst.get("sell_regulatory_bps", 0.0)),
    }


def compute_fee(fees: dict[str, Any], venue: str, instrument: str, liquidity: str,
                side: str, qty: float, price: float) -> float:
    """Exchange/broker fee for one fill. liquidity: 'maker' | 'taker'."""
    if qty <= 0:
        return 0.0
    r = fee_rates(fees, venue, instrument)
    notional = qty * price
    bps = r["maker_bps"] if liquidity == "maker" else r["taker_bps"]
    fee = notional * bps / 10_000.0 + qty * r["per_share"]
    if side == "sell":
        fee += notional * r["sell_regulatory_bps"] / 10_000.0
    if fee > 0 or r["min_per_order"] > 0:
        fee = max(fee, r["min_per_order"])
    return fee


def walk_book(levels: list[list[float]], qty: float) -> dict[str, Any]:
    """Consume `qty` from price levels [[price, amount], ...] (best first).
    Returns filled qty, VWAP, best price, worst price and levels used."""
    remaining, cost, used, worst = qty, 0.0, 0, None
    for lvl in levels:
        price, amount = float(lvl[0]), float(lvl[1])
        if remaining <= 0:
            break
        take = min(remaining, amount)
        if take <= 0:
            continue
        cost += take * price
        remaining -= take
        used += 1
        worst = price
    filled = qty - max(remaining, 0.0)
    return {
        "filled": filled,
        "vwap": cost / filled if filled > 0 else None,
        "best": float(levels[0][0]) if levels else None,
        "worst": worst,
        "levels_used": used,
        "depth_exhausted": remaining > 1e-12,
    }


def sqrt_impact_fraction(qty: float, adv_units: float, sigma_daily: float, coefficient: float = 0.5) -> float:
    """Square-root market impact: Y * sigma_daily * sqrt(Q / ADV). 0 if ADV unknown."""
    if qty <= 0 or not adv_units or adv_units <= 0 or not sigma_daily:
        return 0.0
    return coefficient * sigma_daily * math.sqrt(qty / adv_units)


@dataclass
class FillResult:
    asset: str
    side: str
    requested_qty: float
    qty: float
    mid: float
    price: float                # average execution price (VWAP)
    fee: float
    spread_cost: float
    impact_cost: float
    liquidity: str
    model: str
    fill_ratio: float
    notes: list[str] = field(default_factory=list)
    best: float | None = None
    levels_used: int | None = None

    @property
    def gross_notional(self) -> float:
        return self.qty * self.mid

    @property
    def total_cost(self) -> float:
        return self.fee + self.spread_cost + self.impact_cost

    def cash_flow(self) -> float:
        """Signed cash change: negative for buys, positive for sells."""
        if self.side == "buy":
            return -(self.qty * self.price + self.fee)
        return self.qty * self.price - self.fee

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["total_cost"] = self.total_cost
        d["cost_bps"] = (self.total_cost / self.gross_notional * 10_000.0) if self.gross_notional else 0.0
        return d


def _participation_cap(ctx: dict[str, Any], sim: dict[str, Any]) -> float | None:
    avg_vol = ctx.get("avg_volume")
    part = sim.get("max_participation")
    if avg_vol and part:
        return float(avg_vol) * float(part)
    return None


def modelled_half_spread_frac(ctx: dict[str, Any], sim: dict[str, Any]) -> float:
    kind = ctx.get("kind", "crypto")
    mins = sim.get("min_half_spread_bps", {}) or {}
    min_bps = float(mins.get(kind, 1.0)) if isinstance(mins, dict) else float(mins)
    atr_pct = float(ctx.get("atr_pct") or 0.0)
    return max(min_bps / 10_000.0, float(sim.get("spread_atr_fraction", 0.02)) * atr_pct)


def sigma_daily(ctx: dict[str, Any]) -> float:
    """Daily volatility estimate from ATR% scaled by bars/day (ATR ~ 1.25 sigma)."""
    atr_pct = float(ctx.get("atr_pct") or 0.0)
    bpd = float(ctx.get("bars_per_day") or 1.0)
    return (atr_pct / 1.25) * math.sqrt(max(bpd, 1e-9))


def adv_units(ctx: dict[str, Any]) -> float:
    return float(ctx.get("avg_volume") or 0.0) * float(ctx.get("bars_per_day") or 1.0)


def simulate_fill(
    asset: str,
    side: str,
    qty: float,
    mid: float,
    ctx: dict[str, Any],
    sim: dict[str, Any],
    fees: dict[str, Any],
    book: dict[str, Any] | None = None,
    order_type: str = "market",
    limit_price: float | None = None,
) -> FillResult:
    """Simulate one fill with spread, impact, fees and partial-fill caps."""
    side = side.lower()
    venue, inst = ctx.get("venue", "default"), ctx.get("instrument", "spot")
    notes: list[str] = []
    cap = _participation_cap(ctx, sim)
    target = qty
    if cap is not None and cap < qty:
        target = cap
        notes.append(f"participation cap {sim.get('max_participation'):.0%} of avg bar volume -> {cap:.6g}")

    if order_type == "limit":
        px = float(limit_price if limit_price is not None else mid)
        fee = compute_fee(fees, venue, inst, "maker", side, target, px)
        # Spread is negative cost for a passive fill vs mid; keep the identity exact.
        spread = (px - mid) * target if side == "buy" else (mid - px) * target
        notes.append("maker fill assumed at limit price (ignores queue position / non-fill risk)")
        return FillResult(asset, side, qty, target, mid, px, fee, spread, 0.0, "maker", "maker_limit",
                          target / qty if qty else 0.0, notes)

    if book and book.get("bids") and book.get("asks"):
        levels = book["asks"] if side == "buy" else book["bids"]
        best_bid, best_ask = float(book["bids"][0][0]), float(book["asks"][0][0])
        book_mid = (best_bid + best_ask) / 2.0
        w = walk_book(levels, target)
        filled = w["filled"]
        if w["depth_exhausted"]:
            notes.append(f"order book depth exhausted after {w['levels_used']} levels")
        if filled <= 0:
            return FillResult(asset, side, qty, 0.0, book_mid, book_mid, 0.0, 0.0, 0.0, "taker", "order_book", 0.0, notes)
        vwap, best = float(w["vwap"]), float(w["best"])
        if side == "buy":
            spread, impact = (best - book_mid) * filled, (vwap - best) * filled
        else:
            spread, impact = (book_mid - best) * filled, (best - vwap) * filled
        fee = compute_fee(fees, venue, inst, "taker", side, filled, vwap)
        notes.append(f"live order book {book.get('source', '')} @ {book.get('timestamp', '')}".strip())
        return FillResult(asset, side, qty, filled, book_mid, vwap, fee, spread, impact, "taker", "order_book",
                          filled / qty if qty else 0.0, notes, best=best, levels_used=w["levels_used"])

    half = modelled_half_spread_frac(ctx, sim)
    imp = sqrt_impact_fraction(target, adv_units(ctx), sigma_daily(ctx), float(sim.get("impact_coefficient", 0.5)))
    sign = 1.0 if side == "buy" else -1.0
    best = mid * (1.0 + sign * half)
    px = mid * (1.0 + sign * (half + imp))
    spread, impact = half * mid * target, imp * mid * target
    fee = compute_fee(fees, venue, inst, "taker", side, target, px)
    notes.append(f"modelled half-spread {half * 1e4:.2f} bps, sqrt impact {imp * 1e4:.2f} bps")
    return FillResult(asset, side, qty, target, mid, px, fee, spread, impact, "taker", "sqrt_impact",
                      target / qty if qty else 0.0, notes, best=best)


def estimate_round_trip_bps(qty: float, mid: float, ctx: dict[str, Any], sim: dict[str, Any],
                            fees: dict[str, Any], book: dict[str, Any] | None = None,
                            funding_rate_8h: float | None = None, hold_hours: float = 0.0) -> dict[str, float]:
    """Pre-trade estimate: entry (book or model) + exit (modelled) + funding."""
    entry = simulate_fill("est", "buy", qty, mid, ctx, sim, fees, book)
    q = entry.qty or qty
    exit_ = simulate_fill("est", "sell", q, mid, ctx, sim, fees, None)
    notional = q * mid if q and mid else 1.0
    funding = 0.0
    if ctx.get("instrument") == "perp" and funding_rate_8h:
        funding = notional * funding_rate_8h * (hold_hours / 8.0)
    total = entry.total_cost + exit_.total_cost + funding
    return {
        "entry_bps": entry.total_cost / notional * 1e4,
        "exit_bps": exit_.total_cost / notional * 1e4,
        "funding_bps": funding / notional * 1e4,
        "total_bps": total / notional * 1e4,
        "fillable_qty": entry.qty,
        "model": entry.model,
    }


# ---------------------------------------------------------------------------
# Funding (perpetual swaps)
# ---------------------------------------------------------------------------

FUNDING_HOURS_UTC = (0, 8, 16)


def funding_times(start: datetime, end: datetime) -> list[datetime]:
    """Funding timestamps t (00/08/16 UTC) with start < t <= end."""
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    t = start.replace(minute=0, second=0, microsecond=0)
    out = []
    while t <= end:
        if t > start and t.hour in FUNDING_HOURS_UTC:
            out.append(t)
        t += timedelta(hours=1)
    return out


def funding_payment(qty: float, mark: float, rate_8h: float, intervals: int) -> float:
    """Positive = cost paid by a long (when rate > 0); negative = received."""
    return qty * mark * rate_8h * intervals
