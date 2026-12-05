"""CSV loading helpers. Accepts the project's own format and common
exports such as Yahoo Finance (Date, Open, High, Low, Close, Adj Close,
Volume). Lines starting with `#` are treated as comments."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

REQUIRED = ("date", "open", "high", "low", "close", "volume")

# Case-insensitive aliases -> canonical names.
ALIASES = {
    "date": "date",
    "time": "date",
    "timestamp": "date",
    "datetime": "date",
    "open": "open",
    "high": "high",
    "low": "low",
    "close": "close",
    "adj close": "adj_close",
    "adj_close": "adj_close",
    "adjclose": "adj_close",
    "volume": "volume",
    "vol": "volume",
}


def load_prices(path: str | Path) -> pd.DataFrame:
    """Load an OHLCV CSV into a clean, sorted DataFrame.

    Column names are matched case-insensitively. If `Adj Close` is present
    and you would rather mark-to-market on split-adjusted prices, pass the
    file as-is: we keep raw `close` and also expose `adj_close`. The
    strategy uses `close` by default (which is already adjusted on a
    typical Yahoo Finance download).
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"price CSV not found: {path}")

    raw = pd.read_csv(path, comment="#", skipinitialspace=True)
    rename = {}
    for col in raw.columns:
        key = str(col).strip().lower()
        if key in ALIASES:
            rename[col] = ALIASES[key]
    raw = raw.rename(columns=rename)

    missing = [c for c in ("date", "close") if c not in raw.columns]
    if missing:
        raise ValueError(
            f"{path} is missing required column(s): {', '.join(missing)}. "
            "Expected at least date,close. Preferred header: "
            "date,open,high,low,close,volume"
        )

    # Optional OHLC columns: fill open/high/low from close if absent so
    # the backtest and chart still run on a close-only file.
    for col in ("open", "high", "low"):
        if col not in raw.columns:
            raw[col] = raw["close"]
    if "volume" not in raw.columns:
        raw["volume"] = 0

    raw["date"] = pd.to_datetime(raw["date"], errors="coerce")
    if raw["date"].isna().any():
        bad = int(raw["date"].isna().sum())
        raise ValueError(f"{path} has {bad} row(s) with an unparseable date")

    for col in ("open", "high", "low", "close", "volume"):
        raw[col] = pd.to_numeric(raw[col], errors="coerce")

    raw = raw.dropna(subset=["close"]).sort_values("date").drop_duplicates(
        subset=["date"], keep="last"
    )
    raw = raw.reset_index(drop=True)
    # Keep dates as ISO strings in the signal feed (easy for JSON / SQLite).
    raw["date"] = raw["date"].dt.strftime("%Y-%m-%d")
    return raw


def signal_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Narrow the feed to the columns the trading module will consume."""
    cols = [
        c
        for c in (
            "date",
            "open",
            "high",
            "low",
            "close",
            "volume",
            "sma_fast",
            "sma_slow",
            "rsi",
            "action",
            "reason",
        )
        if c in frame.columns
    ]
    return frame[cols].copy()
