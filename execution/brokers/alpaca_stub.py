"""Alpaca paper-trading adapter (stub).

To implement: pip install alpaca-py, read ALPACA_API_KEY / ALPACA_API_SECRET
from .env, use TradingClient(key, secret, paper=True), submit MarketOrderRequest,
poll the order, and return a FillResult. Left unimplemented on purpose."""

from __future__ import annotations

from execution.brokers.base import Broker


class AlpacaPaperBroker(Broker):
    name = "alpaca_paper"

    def __init__(self, cfg, env):
        self.has_keys = bool(env.get("ALPACA_API_KEY") and env.get("ALPACA_API_SECRET"))

    def execute(self, *a, **k):
        raise NotImplementedError("Alpaca paper adapter is a stub; use broker: paper or implement alpaca_stub.py")
