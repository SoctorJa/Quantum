"""PaperBroker: local simulated fills (default). Uses the live order book when a
book_provider returns one, otherwise the modelled spread + sqrt impact."""

from __future__ import annotations

from typing import Any, Callable

from execution.brokers.base import Broker
from execution.costs import FillResult, simulate_fill


class PaperBroker(Broker):
    name = "paper"
    is_live = False

    def __init__(self, cfg: dict[str, Any], fees: dict[str, Any],
                 book_provider: Callable[[dict[str, Any]], dict | None] | None = None):
        self.sim = cfg.get("simulation", {})
        self.fees = fees
        self.book_provider = book_provider

    def get_book(self, ctx: dict[str, Any]) -> dict | None:
        if not self.book_provider or not self.sim.get("use_live_order_book", True):
            return None
        try:
            return self.book_provider(ctx)
        except Exception:
            return None

    def execute(self, asset, side, qty, ctx, order_type="market", limit_price=None) -> FillResult:
        book = self.get_book(ctx) if order_type == "market" else None
        mid = float(ctx.get("ref_price") or ctx["close"])
        return simulate_fill(asset, side, qty, mid, ctx, self.sim, self.fees, book=book,
                             order_type=order_type, limit_price=limit_price)
