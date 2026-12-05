"""Append-only decision log (JSON Lines) with ISO timestamps and secret redaction."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()


def now_iso() -> str:
    """Local time with UTC offset, e.g. 2026-12-04T23:00:05+01:00."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


class DecisionLog:
    def __init__(self, path: str | Path, secrets: list[str] | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.secrets = [s for s in (secrets or []) if s]

    def redact(self, text: str) -> str:
        for s in self.secrets:
            text = text.replace(s, "***")
        return text

    def write(self, event: str, **fields: Any) -> dict[str, Any]:
        rec = {"ts": now_iso(), "event": event, **fields}
        line = self.redact(json.dumps(rec, ensure_ascii=False, default=str))
        with _LOCK, self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return json.loads(line)

    def tail(self, limit: int = 200) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()[-limit:]
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
        return out
