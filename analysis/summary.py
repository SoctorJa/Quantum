"""Consolidated multi-indicator signal summary for one asset/timeframe.

Each indicator casts a vote in {-1, 0, +1} with a weight and a Chinese
reason. Score = 100 * sum(w * vote) / sum(w), in [-100, 100].

Labels: >= 40 STRONG_BUY, >= 15 BUY, <= -15 SELL, <= -40 STRONG_SELL,
otherwise NEUTRAL. This is a rules-based summary, not a prediction.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from analysis import indicators as ind

PERIODS_PER_YEAR = {
    ("stock", "1d"): 252, ("stock", "1w"): 52, ("stock", "1M"): 12,
    ("crypto", "1h"): 24 * 365, ("crypto", "4h"): 6 * 365,
    ("crypto", "1d"): 365, ("crypto", "1w"): 52,
}
BARS_PER_DAY = {"1h": 24, "4h": 6, "1d": 1, "1w": 1 / 7, "1M": 1 / 30}

LABELS_ZH = {
    "STRONG_BUY": "强烈看多", "BUY": "看多", "NEUTRAL": "中性",
    "SELL": "看空", "STRONG_SELL": "强烈看空",
}

WEIGHTS = {
    "trend_sma": 1.5, "ema_cross": 1.0, "macd": 1.0, "rsi": 1.0,
    "bollinger": 0.75, "obv": 0.75, "vwap": 0.5, "sr": 0.75,
    "fib": 0.5, "mtf": 1.5,
}


def periods_per_year(kind: str, tf: str) -> float:
    return float(PERIODS_PER_YEAR.get((kind, tf), 252))


def label_for(score: float) -> str:
    if score >= 40:
        return "STRONG_BUY"
    if score >= 15:
        return "BUY"
    if score <= -40:
        return "STRONG_SELL"
    if score <= -15:
        return "SELL"
    return "NEUTRAL"


def _f(x: Any) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(v) or np.isinf(v) else v


def compute_indicators(df: pd.DataFrame, kind: str = "stock", tf: str = "1d") -> pd.DataFrame:
    """Add every per-bar indicator column used by the chart and summary."""
    out = df.copy()
    c, h, l, v = out["close"], out["high"], out["low"], out["volume"]
    out["sma20"], out["sma50"], out["sma200"] = ind.sma(c, 20), ind.sma(c, 50), ind.sma(c, 200)
    out["ema12"], out["ema26"] = ind.ema(c, 12), ind.ema(c, 26)
    out["rsi"] = ind.rsi(c, 14).to_numpy()
    m = ind.macd(c)
    out["macd"], out["macd_signal"], out["macd_hist"] = m["macd"], m["signal"], m["histogram"]
    bb = ind.bollinger(c, 20, 2.0)
    out["bb_mid"], out["bb_upper"], out["bb_lower"] = bb["mid"], bb["upper"], bb["lower"]
    out["vol_ma"] = ind.volume_ma(v, 20)
    out["vol_spike"] = ind.volume_spikes(v, 20, 2.0)
    out["obv"] = ind.obv(c, v)
    out["vwap"] = ind.vwap(h, l, c, v, period=20)
    out["atr"] = ind.atr(h, l, c, 14).to_numpy()
    out["hv"] = ind.historical_volatility(c, 20, periods_per_year(kind, tf))
    return out


def composite_score_series(df: pd.DataFrame) -> pd.Series:
    """Vectorised per-bar composite (trend, EMA, MACD, RSI, Bollinger, OBV,
    VWAP) in [-100, 100], used by the 'composite' backtest strategy.
    Uses only data up to each bar (no look-ahead)."""
    x = df if "sma50" in df.columns else compute_indicators(df)
    c = x["close"]
    votes = {
        "trend_sma": np.where(x["sma50"].isna(), np.nan,
                              np.where((c > x["sma50"]) & (x["sma20"] > x["sma50"]), 1,
                                       np.where((c < x["sma50"]) & (x["sma20"] < x["sma50"]), -1, 0))),
        "ema_cross": np.where(x["ema26"].isna(), np.nan, np.sign(x["ema12"] - x["ema26"])),
        "macd": np.where(x["macd_hist"].isna(), np.nan, np.sign(x["macd_hist"])),
        "rsi": np.where(x["rsi"].isna(), np.nan, np.where(x["rsi"] < 30, 1, np.where(x["rsi"] > 70, -1, 0))),
        "bollinger": np.where(x["bb_mid"].isna(), np.nan,
                              np.where(c < x["bb_lower"], 1, np.where(c > x["bb_upper"], -1, 0))),
        "obv": np.sign(x["obv"].diff(20)).to_numpy(),
        "vwap": np.where(x["vwap"].isna(), np.nan, np.sign(c - x["vwap"])),
    }
    num = np.zeros(len(x))
    den = np.zeros(len(x))
    for k, arr in votes.items():
        arr = np.asarray(arr, dtype=float)
        ok = ~np.isnan(arr)
        num[ok] += WEIGHTS[k] * arr[ok]
        den[ok] += WEIGHTS[k]
    with np.errstate(invalid="ignore", divide="ignore"):
        score = np.where(den > 0, 100.0 * num / den, np.nan)
    return pd.Series(score, index=x.index, name="composite")


def consolidated_summary(
    df: pd.DataFrame,
    kind: str = "stock",
    tf: str = "1d",
    mtf: dict | None = None,
) -> dict[str, Any]:
    """Full summary for the latest bar of `df` (an OHLCV frame)."""
    x = compute_indicators(df, kind, tf)
    last = x.iloc[-1]
    prev = x.iloc[-2] if len(x) > 1 else last
    c = float(last["close"])
    votes: list[dict[str, Any]] = []

    def vote(key: str, name: str, v: int | None, value: Any, reason: str) -> None:
        votes.append({"key": key, "name": name, "vote": v, "weight": WEIGHTS.get(key, 0.0),
                      "value": value, "reason": reason})

    # 1) SMA trend
    s20, s50 = _f(last["sma20"]), _f(last["sma50"])
    if s50 is None or s20 is None:
        vote("trend_sma", "均线趋势", None, None, "数据不足（需要 50 根K线）")
    elif c > s50 and s20 > s50:
        vote("trend_sma", "均线趋势", 1, {"sma20": s20, "sma50": s50}, "价格和 SMA20 都在 SMA50 之上，趋势向上")
    elif c < s50 and s20 < s50:
        vote("trend_sma", "均线趋势", -1, {"sma20": s20, "sma50": s50}, "价格和 SMA20 都在 SMA50 之下，趋势向下")
    else:
        vote("trend_sma", "均线趋势", 0, {"sma20": s20, "sma50": s50}, "价格与均线交织，趋势不明")

    # 2) EMA 12/26
    e12, e26 = _f(last["ema12"]), _f(last["ema26"])
    if e26 is None:
        vote("ema_cross", "EMA 12/26", None, None, "数据不足")
    else:
        crossed = (prev["ema12"] - prev["ema26"]) * (e12 - e26) < 0
        v = 1 if e12 > e26 else -1
        vote("ema_cross", "EMA 12/26", v, {"ema12": e12, "ema26": e26},
             ("刚刚" if crossed else "") + ("EMA12 在 EMA26 之上" if v > 0 else "EMA12 在 EMA26 之下"))

    # 3) MACD
    hist, phist = _f(last["macd_hist"]), _f(prev["macd_hist"])
    if hist is None:
        vote("macd", "MACD", None, None, "数据不足")
    else:
        rising = phist is not None and hist > phist
        v = 1 if hist > 0 else -1
        vote("macd", "MACD", v, {"macd": _f(last["macd"]), "signal": _f(last["macd_signal"]), "hist": hist},
             f"柱状图{'为正' if v > 0 else '为负'}，且{'在放大' if rising == (v > 0) else '在收敛'}")

    # 4) RSI
    r = _f(last["rsi"])
    if r is None:
        vote("rsi", "RSI(14)", None, None, "数据不足")
    elif r < 30:
        vote("rsi", "RSI(14)", 1, r, f"RSI {r:.1f} 低于 30，超卖，可能反弹")
    elif r > 70:
        vote("rsi", "RSI(14)", -1, r, f"RSI {r:.1f} 高于 70，超买，可能回落")
    else:
        vote("rsi", "RSI(14)", 0, r, f"RSI {r:.1f} 处于中性区间")

    # 5) Bollinger
    up, lo, mid = _f(last["bb_upper"]), _f(last["bb_lower"]), _f(last["bb_mid"])
    if up is None:
        vote("bollinger", "布林带", None, None, "数据不足")
    else:
        pct_b = (c - lo) / (up - lo) if up != lo else 0.5
        v = 1 if c < lo else -1 if c > up else 0
        reason = "收盘跌破下轨（偏超卖）" if v > 0 else "收盘突破上轨（偏超买）" if v < 0 else f"位于带内，%B={pct_b:.2f}"
        vote("bollinger", "布林带", v, {"upper": up, "mid": mid, "lower": lo, "pct_b": round(pct_b, 3)}, reason)

    # 6) Volume / OBV
    obv_slope = _f(x["obv"].diff(20).iloc[-1])
    spike = bool(last["vol_spike"])
    if obv_slope is None:
        vote("obv", "成交量/OBV", None, None, "数据不足")
    else:
        v = 1 if obv_slope > 0 else -1 if obv_slope < 0 else 0
        vote("obv", "成交量/OBV", v, {"obv_change_20": obv_slope, "volume_spike": spike,
                                      "vol_vs_ma": _f(last["volume"] / last["vol_ma"]) if _f(last["vol_ma"]) else None},
             f"OBV 近20根{'上升，资金流入' if v > 0 else '下降，资金流出' if v < 0 else '持平'}" + ("；今天放量" if spike else ""))

    # 7) VWAP
    vw = _f(last["vwap"])
    if vw is None:
        vote("vwap", "VWAP(20)", None, None, "数据不足")
    else:
        v = 1 if c > vw else -1
        vote("vwap", "VWAP(20)", v, vw, f"价格{'高于' if v > 0 else '低于'}20根滚动 VWAP")

    # 8) Support / resistance
    atr_v = _f(last["atr"]) or 0.0
    sr = ind.support_resistance(x["high"], x["low"], x["close"])
    supports = [s for s in sr if s["kind"] == "support"]
    resist = [s for s in sr if s["kind"] == "resistance"]
    near_s = max(supports, key=lambda d: d["price"]) if supports else None
    near_r = min(resist, key=lambda d: d["price"]) if resist else None
    if atr_v and near_s and c - near_s["price"] <= atr_v:
        vote("sr", "支撑/阻力", 1, {"support": near_s["price"], "resistance": near_r and near_r["price"]},
             f"接近支撑位 {near_s['price']:.4g}（1 个 ATR 内）")
    elif atr_v and near_r and near_r["price"] - c <= atr_v:
        vote("sr", "支撑/阻力", -1, {"support": near_s and near_s["price"], "resistance": near_r["price"]},
             f"接近阻力位 {near_r['price']:.4g}（1 个 ATR 内）")
    else:
        vote("sr", "支撑/阻力", 0, {"support": near_s and near_s["price"], "resistance": near_r and near_r["price"]},
             "离最近的支撑和阻力都较远")

    # 9) Fibonacci
    fib = ind.fibonacci_levels(x["high"], x["low"], lookback=min(120, len(x)))
    lv = fib["levels"]
    if not lv:
        vote("fib", "斐波那契", None, None, "数据不足")
    else:
        a, b = sorted([lv["38.2%"], lv["61.8%"]])
        in_zone = a <= c <= b
        if fib["trend"] == "up" and in_zone:
            vote("fib", "斐波那契", 1, lv, "上升波段回撤到 38.2%–61.8% 区间（常见回调买区）")
        elif fib["trend"] == "down" and in_zone:
            vote("fib", "斐波那契", -1, lv, "下跌波段反弹到 38.2%–61.8% 区间（常见反弹压力区）")
        else:
            vote("fib", "斐波那契", 0, lv, f"{'上升' if fib['trend'] == 'up' else '下跌'}波段，价格不在关键回撤区")

    # 10) Multi-timeframe agreement
    if mtf and mtf.get("score") is not None:
        v = 1 if mtf["bias"] == "up" else -1 if mtf["bias"] == "down" else 0
        vote("mtf", "多周期共振", v, {"agreement": mtf["agreement"], "bias": mtf["bias"]},
             f"{len(mtf['timeframes'])} 个周期中 {mtf['aligned_up']} 个向上、{mtf['aligned_down']} 个向下")
    else:
        vote("mtf", "多周期共振", None, None, "未计算")

    num = sum(v["weight"] * v["vote"] for v in votes if v["vote"] is not None)
    den = sum(v["weight"] for v in votes if v["vote"] is not None)
    score = round(100.0 * num / den, 1) if den else 0.0
    label = label_for(score)
    atr_pct = atr_v / c if c else None
    return {
        "timeframe": tf,
        "date": str(x.index[-1]),
        "close": c,
        "score": score,
        "label": label,
        "label_zh": LABELS_ZH[label],
        "action": "BUY" if label in ("BUY", "STRONG_BUY") else "SELL" if label in ("SELL", "STRONG_SELL") else "HOLD",
        "votes": votes,
        "bullish": sum(1 for v in votes if v["vote"] == 1),
        "bearish": sum(1 for v in votes if v["vote"] == -1),
        "neutral": sum(1 for v in votes if v["vote"] == 0),
        "readings": {
            "rsi": r, "macd_hist": hist, "atr": atr_v or None, "atr_pct": atr_pct,
            "hv_annual": _f(last["hv"]), "vwap": vw, "volume": _f(last["volume"]),
            "vol_ma": _f(last["vol_ma"]), "volume_spike": spike,
            "high": _f(last["high"]), "low": _f(last["low"]),
            "avg_volume_20": _f(x["volume"].iloc[-20:].mean()),
        },
        "fibonacci": fib,
        "support_resistance": sr,
        "mtf": mtf,
    }
