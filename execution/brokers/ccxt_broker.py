"""CCXT broker adapter.

Safety:
- Sandbox/testnet by default (exchange.set_sandbox_mode(True)).
- Real money only if ALL of: config ccxt.live_trading == true,
  ccxt.live_confirm == "I_UNDERSTAND_THIS_USES_REAL_MONEY", and env
  CONFIRM_LIVE_TRADING == "yes". Otherwise construction fails or stays sandboxed.
- API keys come only from .env / OS env (<EXCHANGE>_API_KEY / _API_SECRET /
  _API_PASSWORD) and are passed only to the CCXT client. Never logged.
"""

from __future__ import annotations

from typing import Any

from execution.brokers.base import Broker
from execution.costs import FillResult, compute_fee

LIVE_PHRASE = "I_UNDERSTAND_THIS_USES_REAL_MONEY"


class LiveTradingNotConfirmed(RuntimeError):
    pass


class CCXTBroker(Broker):
    name = "ccxt"

    def __init__(self, cfg: dict[str, Any], fees: dict[str, Any], env: dict[str, str],
                 log: Any = None, exchange_obj: Any = None):
        c = cfg.get("ccxt", {})
        self.exchange_id = c.get("exchange", "binance")
        self.fees = fees
        self.log = log
        want_live = bool(c.get("live_trading", False))
        confirmed = c.get("live_confirm") == LIVE_PHRASE and env.get("CONFIRM_LIVE_TRADING", "").lower() == "yes"
        if want_live and not confirmed:
            raise LiveTradingNotConfirmed(
                "live_trading requested but not confirmed (need ccxt.live_confirm phrase and CONFIRM_LIVE_TRADING=yes)")
        self.is_live = want_live and confirmed
        self.sandbox = not self.is_live
        prefix = self.exchange_id.upper()
        creds = {"apiKey": env.get(f"{prefix}_API_KEY"), "secret": env.get(f"{prefix}_API_SECRET")}
        if env.get(f"{prefix}_API_PASSWORD"):
            creds["password"] = env.get(f"{prefix}_API_PASSWORD")
        if exchange_obj is None:
            import ccxt
            exchange_obj = getattr(ccxt, self.exchange_id)({**creds, "enableRateLimit": True, "timeout": 15000})
        else:
            for k, v in creds.items():
                setattr(exchange_obj, k, v)
        if self.sandbox:
            exchange_obj.set_sandbox_mode(True)
        self.ex = exchange_obj
        if log is not None:
            log.write("broker_init", broker="ccxt", exchange=self.exchange_id, sandbox=self.sandbox,
                      live=self.is_live, has_keys=bool(creds.get("apiKey")))

    def execute(self, asset, side, qty, ctx, order_type="market", limit_price=None) -> FillResult:
        symbol = ctx.get("perp_symbol") if ctx.get("instrument") == "perp" else ctx.get("symbol")
        mid = float(ctx.get("ref_price") or ctx["close"])
        if order_type == "limit":
            o = self.ex.create_order(symbol, "limit", side, qty, limit_price)
        else:
            o = self.ex.create_order(symbol, "market", side, qty)
        filled = float(o.get("filled") or 0.0)
        avg = float(o.get("average") or o.get("price") or mid)
        fee_info = o.get("fee") or {}
        fee = float(fee_info.get("cost")) if fee_info.get("cost") is not None else compute_fee(
            self.fees, ctx.get("venue", self.exchange_id), ctx.get("instrument", "spot"),
            "maker" if order_type == "limit" else "taker", side, filled, avg)
        slip = (avg - mid) * filled if side == "buy" else (mid - avg) * filled
        return FillResult(asset, side, qty, filled, mid, avg, fee, 0.0, slip,
                          "maker" if order_type == "limit" else "taker",
                          "exchange_live" if self.is_live else "exchange_sandbox",
                          filled / qty if qty else 0.0,
                          [f"order id {o.get('id')} status {o.get('status')}; spread+impact combined as slippage vs mid"])
