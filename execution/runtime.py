"""Build a fully wired ExecutionEngine from config files and .env."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from execution.brokers import make_broker
from execution.costs import load_fees, load_yaml
from execution.engine import ExecutionEngine
from execution.env import load_env, secret_values
from execution.logger import DecisionLog
from execution.notifier import Notifier
from execution.state import State

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    return load_yaml(path or ROOT / "config" / "execution.yaml")


def build_engine(cfg: dict[str, Any] | None = None, mode: str | None = None, broker: str | None = None,
                 root: Path | None = None, live_data: bool = True, env: dict[str, str] | None = None,
                 http_post=None) -> ExecutionEngine:
    root = Path(root) if root else ROOT
    cfg = cfg or load_config(root / "config" / "execution.yaml")
    env = env if env is not None else load_env(root / ".env")
    log = DecisionLog(root / cfg.get("decision_log", "logs/decisions.jsonl"), secret_values(env))
    state = State(root / cfg.get("state_db", "state/paper.sqlite"), float(cfg.get("initial_cash", 100000)))
    fees = load_fees(root / "config" / "fees.yaml")
    book_provider = funding_provider = None
    if live_data:
        from execution.providers import ccxt_book_provider, ccxt_funding_provider
        book_provider = ccxt_book_provider(int(cfg.get("simulation", {}).get("book_depth", 50)))
        funding_provider = ccxt_funding_provider
    br = make_broker(broker or cfg.get("broker", "paper"), cfg, fees, env, log=log, book_provider=book_provider)
    notifier = Notifier(env, cfg.get("notifications"), http_post=http_post, log=log)
    return ExecutionEngine(cfg, state, br, log, notifier, fees, mode=mode, funding_provider=funding_provider, root=root)
