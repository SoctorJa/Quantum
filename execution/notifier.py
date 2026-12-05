"""Trade notifications: Telegram bot + generic JSON webhook. No-op if unset.

Secrets (bot token, webhook URL) are read from .env / OS env and never
logged: errors are logged with the channel name only."""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Callable

HttpPost = Callable[[str, bytes, dict[str, str]], int]


def _default_post(url: str, body: bytes, headers: dict[str, str]) -> int:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310 (fixed https endpoints from config)
        return resp.status


def format_trade(evt: dict[str, Any]) -> str:
    side = {"buy": "买入", "sell": "卖出"}.get(str(evt.get("side")).lower(), evt.get("side"))
    parts = [
        f"[{evt.get('mode', '')}/{evt.get('broker', 'paper')}] {side} {evt.get('asset')}",
        f"数量 {evt.get('qty'):.6g} @ {evt.get('price'):.6g}" if evt.get("qty") is not None else "",
        f"费用 {evt.get('fee', 0):.4f}" if evt.get("fee") is not None else "",
        f"原因: {evt.get('reason', '')}",
    ]
    if evt.get("net_pnl") is not None:
        parts.append(f"净盈亏 {evt['net_pnl']:.2f}")
    if evt.get("synthetic"):
        parts.append("(模拟/合成数据)")
    return " | ".join(p for p in parts if p)


class Notifier:
    def __init__(self, env: dict[str, str], cfg: dict[str, Any] | None = None,
                 http_post: HttpPost | None = None, log: Any = None):
        cfg = cfg or {}
        self.token = env.get("TELEGRAM_BOT_TOKEN") if cfg.get("telegram", True) else None
        self.chat_id = env.get("TELEGRAM_CHAT_ID") if cfg.get("telegram", True) else None
        self.webhook = env.get("NOTIFY_WEBHOOK_URL") if cfg.get("webhook", True) else None
        self.post = http_post or _default_post
        self.log = log

    @property
    def channels(self) -> list[str]:
        ch = []
        if self.token and self.chat_id:
            ch.append("telegram")
        if self.webhook:
            ch.append("webhook")
        return ch

    def notify_trade(self, evt: dict[str, Any]) -> dict[str, str]:
        results: dict[str, str] = {}
        text = format_trade(evt)
        if self.token and self.chat_id:
            try:
                body = json.dumps({"chat_id": self.chat_id, "text": text}).encode()
                code = self.post(f"https://api.telegram.org/bot{self.token}/sendMessage", body,
                                 {"Content-Type": "application/json"})
                results["telegram"] = f"ok:{code}"
            except Exception as err:
                results["telegram"] = f"error:{type(err).__name__}"
        if self.webhook:
            try:
                body = json.dumps({"type": "trade", "text": text, "trade": evt}, default=str).encode()
                code = self.post(self.webhook, body, {"Content-Type": "application/json"})
                results["webhook"] = f"ok:{code}"
            except Exception as err:
                results["webhook"] = f"error:{type(err).__name__}"
        if self.log is not None:
            self.log.write("notification", channels=results or "none_configured", asset=evt.get("asset"), side=evt.get("side"))
        return results
