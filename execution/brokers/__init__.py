from execution.brokers.base import Broker
from execution.brokers.paper import PaperBroker

__all__ = ["Broker", "PaperBroker", "make_broker"]


def make_broker(name: str, cfg: dict, fees: dict, env: dict, log=None, book_provider=None):
    if name == "paper":
        return PaperBroker(cfg, fees, book_provider=book_provider)
    if name == "ccxt":
        from execution.brokers.ccxt_broker import CCXTBroker
        return CCXTBroker(cfg, fees, env, log=log)
    if name == "alpaca_paper":
        from execution.brokers.alpaca_stub import AlpacaPaperBroker
        return AlpacaPaperBroker(cfg, env)
    raise ValueError(f"unknown broker: {name}")
