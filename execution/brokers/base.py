"""Broker adapter interface. Every adapter returns a costs.FillResult with the
same cost decomposition so P&L reporting works identically for all brokers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from execution.costs import FillResult


class Broker(ABC):
    name = "base"
    is_live = False  # True only when real money can move

    @abstractmethod
    def execute(self, asset: str, side: str, qty: float, ctx: dict[str, Any],
                order_type: str = "market", limit_price: float | None = None) -> FillResult:
        """Execute (or simulate) an order and return the fill."""

    def describe(self) -> dict[str, Any]:
        return {"name": self.name, "is_live": self.is_live}
