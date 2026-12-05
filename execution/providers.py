"""Live public-data providers for the paper simulator (no API key needed):
order books via fetch_order_book and perp funding via fetch_funding_rate.
Failures return None so the simulator falls back to its models."""

from __future__ import annotations

from typing import Any

_EX: dict[str, Any] = {}


def _exchange(ex_id: str):
    if ex_id not in _EX:
        import ccxt
        _EX[ex_id] = getattr(ccxt, ex_id)({"enableRateLimit": True, "timeout": 10000})
    return _EX[ex_id]


def ccxt_book_provider(depth: int = 50):
    def provider(ctx: dict[str, Any]) -> dict | None:
        if ctx.get("synthetic") or not ctx.get("exchange") or ctx.get("kind") != "crypto":
            return None
        symbol = ctx.get("perp_symbol") if ctx.get("instrument") == "perp" else ctx.get("symbol")
        try:
            ob = _exchange(ctx["exchange"]).fetch_order_book(symbol, limit=depth)
        except Exception:
            return None
        if not ob.get("bids") or not ob.get("asks"):
            return None
        return {"bids": ob["bids"], "asks": ob["asks"], "timestamp": ob.get("datetime"),
                "source": f"{ctx['exchange']}:{symbol}"}
    return provider


def ccxt_funding_provider(ctx: dict[str, Any]) -> float | None:
    if ctx.get("instrument") != "perp" or not ctx.get("exchange"):
        return None
    sym = ctx.get("perp_symbol") or f"{ctx.get('symbol')}:{str(ctx.get('symbol', '/')).split('/')[-1]}"
    try:
        fr = _exchange(ctx["exchange"]).fetch_funding_rate(sym)
        return float(fr["fundingRate"]) if fr.get("fundingRate") is not None else None
    except Exception:
        return None
