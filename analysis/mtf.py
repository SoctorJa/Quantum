"""Multi-timeframe analysis: resample OHLCV bars and check whether the
trend agrees across timeframes (e.g. stock 1d->1w->1M, crypto 1h->4h->1d->1w)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from analysis.indicators import ema, macd, rsi

# pandas offset aliases. Weekly stock bars end on Friday, crypto weeks on Sunday.
_RULES = {
    "1h": "1h",
    "4h": "4h",
    "1d": "1D",
    "1M": "MS",
}


def _rule(tf: str, kind: str) -> str:
    if tf == "1w":
        return "W-FRI" if kind == "stock" else "W-MON"
    if tf not in _RULES:
        raise ValueError(f"unsupported timeframe: {tf}")
    return _RULES[tf]


def resample_ohlcv(df: pd.DataFrame, timeframe: str, kind: str = "crypto") -> pd.DataFrame:
    """Aggregate bars: open=first, high=max, low=min, close=last, volume=sum.

    Bars are labelled by their *start* time (like exchanges), except stock
    weekly bars, which are labelled by the Friday they end on. Periods with no
    source bars (weekends/holidays) are dropped. The last bar may be partial.
    """
    if not isinstance(df.index, pd.DatetimeIndex):
        raise TypeError("df must have a DatetimeIndex")
    rule = _rule(timeframe, kind)
    if rule == "W-MON":
        # Crypto week Mon 00:00 .. Sun 23:59, labelled by Monday.
        grouper = pd.Grouper(freq="W-MON", label="left", closed="left")
    elif rule == "W-FRI":
        grouper = pd.Grouper(freq="W-FRI", label="right", closed="right")
    else:
        grouper = pd.Grouper(freq=rule, label="left", closed="left")
    out = df.groupby(grouper).agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    out = out.dropna(subset=["close"])
    out.index.name = "date"
    return out


def trend_state(df: pd.DataFrame) -> dict[str, Any]:
    """Trend vote for one timeframe from up to three checks:
    close vs EMA(20), EMA(10) vs EMA(20), MACD histogram sign.
    Returns score in [-1, 1] and a label; None when there is too little data."""
    close = df["close"]
    votes: list[int] = []
    details: dict[str, Any] = {}
    e10, e20 = ema(close, 10).iloc[-1], ema(close, 20).iloc[-1]
    last = float(close.iloc[-1])
    if not np.isnan(e20):
        votes.append(1 if last > e20 else -1)
        details["close_vs_ema20"] = round(last / e20 - 1.0, 4)
    if not np.isnan(e10) and not np.isnan(e20):
        votes.append(1 if e10 > e20 else -1)
    if len(close) >= 35:
        hist = macd(close)["histogram"].iloc[-1]
        if not np.isnan(hist):
            votes.append(1 if hist > 0 else -1)
            details["macd_hist"] = round(float(hist), 6)
    r = rsi(close, 14).iloc[-1] if len(close) > 15 else np.nan
    if not votes:
        return {"score": None, "trend": "insufficient", "votes": 0, "rsi": None, **details}
    score = float(np.mean(votes))
    label = "up" if score > 0.33 else "down" if score < -0.33 else "neutral"
    return {
        "score": round(score, 3),
        "trend": label,
        "votes": len(votes),
        "rsi": None if np.isnan(r) else round(float(r), 2),
        **details,
    }


def default_timeframes(kind: str, base: str) -> list[str]:
    if kind == "stock":
        return ["1d", "1w", "1M"]
    order = ["1h", "4h", "1d", "1w"]
    return order[order.index(base):] if base in order else [base]


def mtf_analysis(df_base: pd.DataFrame, kind: str, base_tf: str, timeframes: list[str] | None = None) -> dict[str, Any]:
    """Run trend_state on each timeframe and report how many agree."""
    tfs = timeframes or default_timeframes(kind, base_tf)
    rows = []
    for tf in tfs:
        frame = df_base if tf == base_tf else resample_ohlcv(df_base, tf, kind=kind)
        state = trend_state(frame)
        rows.append({"timeframe": tf, "bars": int(len(frame)), "last_close": float(frame["close"].iloc[-1]), **state})
    scored = [r["score"] for r in rows if r["score"] is not None]
    ups = sum(1 for r in rows if r["trend"] == "up")
    downs = sum(1 for r in rows if r["trend"] == "down")
    n = len(scored)
    if n == 0:
        bias, agreement = "insufficient", 0.0
    else:
        agreement = max(ups, downs) / n
        bias = "up" if ups > downs else "down" if downs > ups else "mixed"
    return {
        "timeframes": rows,
        "aligned_up": ups,
        "aligned_down": downs,
        "agreement": round(agreement, 3),
        "bias": bias,
        "score": round(float(np.mean(scored)), 3) if scored else None,
    }
