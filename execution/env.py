"""Load secrets from a local .env file and the OS environment.

OS environment variables win over .env. Secrets are never printed; use
`secret_values()` to get the list the decision log must redact."""

from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET_PATTERN = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|PASSPHRASE|WEBHOOK|CHAT_ID)", re.I)


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        out[k.strip()] = v
    return out


def load_env(path: str | Path | None = None, include_os: bool = True) -> dict[str, str]:
    env = parse_env_file(Path(path) if path else ROOT / ".env")
    if include_os:
        for k, v in os.environ.items():
            if SECRET_PATTERN.search(k) or k.startswith(("BINANCE_", "OKX_", "ALPACA_", "TELEGRAM_", "NOTIFY_", "CONFIRM_")):
                env[k] = v
    return {k: v for k, v in env.items() if v != ""}


def secret_values(env: dict[str, str]) -> list[str]:
    """Values that must never appear in logs (length >= 4 to avoid redacting noise)."""
    return sorted({v for k, v in env.items() if SECRET_PATTERN.search(k) and len(v) >= 4}, key=len, reverse=True)
