"""Technical indicators used by the analysis module.

All functions take a 1-D pandas Series (typically the close) and return a
Series or DataFrame aligned to the same index. Values that cannot yet be
computed are NaN.

Conventions (common in charting platforms such as TradingView):
- EMA is SMA-seeded: the first value is the SMA of the first `period`
  observations, then the standard recursive update is applied.
- RSI uses Wilder's smoothing (alpha = 1/period), also SMA-seeded.
- Bollinger Band standard deviation uses the population formula (ddof=0).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _as_float_array(close: pd.Series) -> np.ndarray:
    if not isinstance(close, pd.Series):
        raise TypeError("close must be a pandas Series")
    return close.to_numpy(dtype=float)


def sma(close: pd.Series, period: int) -> pd.Series:
    """Simple moving average over `period` bars."""
    if period < 1:
        raise ValueError("period must be >= 1")
    return close.astype(float).rolling(window=period, min_periods=period).mean()


def _ema_numpy(values: np.ndarray, period: int) -> np.ndarray:
    """SMA-seeded EMA. Leading NaNs are skipped; the seed uses the first
    fully-valid window of `period` observations after that."""
    n = len(values)
    out = np.full(n, np.nan)
    if period < 1:
        raise ValueError("period must be >= 1")
    if n < period:
        return out

    # Skip leading NaNs so MACD's signal line can be computed on a series
    # that itself starts with NaNs.
    start = 0
    while start < n and np.isnan(values[start]):
        start += 1
    end = start + period - 1
    if end >= n:
        return out
    window = values[start : end + 1]
    if np.any(np.isnan(window)):
        # Data has a gap; give up on a clean seed rather than invent values.
        return out

    alpha = 2.0 / (period + 1.0)
    out[end] = float(window.mean())
    for i in range(end + 1, n):
        if np.isnan(values[i]) or np.isnan(out[i - 1]):
            break
        out[i] = alpha * values[i] + (1.0 - alpha) * out[i - 1]
    return out


def ema(close: pd.Series, period: int) -> pd.Series:
    """Exponential moving average, SMA-seeded, alpha = 2 / (period + 1)."""
    if period < 1:
        raise ValueError("period must be >= 1")
    values = _as_float_array(close)
    return pd.Series(_ema_numpy(values, period), index=close.index, name="ema")


def _wilder_average(values: np.ndarray, period: int) -> np.ndarray:
    """Wilder smoothing. `values[0]` is typically NaN (first price change).

    The first average is the simple mean of the first `period` changes
    (indices 1..period). After that:
        avg_t = (avg_{t-1} * (period - 1) + value_t) / period
    """
    n = len(values)
    out = np.full(n, np.nan)
    if n <= period:
        return out
    first = values[1 : period + 1]
    if np.any(np.isnan(first)):
        return out
    out[period] = float(first.mean())
    decay = (period - 1) / period
    alpha = 1.0 / period
    for i in range(period + 1, n):
        if np.isnan(values[i]):
            break
        out[i] = out[i - 1] * decay + values[i] * alpha
    return out


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder Relative Strength Index, typically period=14.

    RSI = 100 - 100 / (1 + avg_gain / avg_loss).
    If there are only gains, RSI is 100; only losses, 0; no movement, 50.
    """
    if period < 1:
        raise ValueError("period must be >= 1")
    prices = _as_float_array(close)
    delta = np.diff(prices, prepend=np.nan)
    gain = np.where(np.isnan(delta), np.nan, np.clip(delta, 0.0, None))
    loss = np.where(np.isnan(delta), np.nan, np.clip(-delta, 0.0, None))

    avg_gain = _wilder_average(gain, period)
    avg_loss = _wilder_average(loss, period)

    out = np.full(len(prices), np.nan)
    valid = ~np.isnan(avg_gain) & ~np.isnan(avg_loss)
    both_zero = valid & (avg_gain == 0.0) & (avg_loss == 0.0)
    only_gain = valid & (avg_loss == 0.0) & (avg_gain > 0.0)
    only_loss = valid & (avg_gain == 0.0) & (avg_loss > 0.0)
    ratio = valid & (avg_loss > 0.0)

    out[both_zero] = 50.0
    out[only_gain] = 100.0
    out[only_loss] = 0.0
    rs = np.empty(len(prices))
    rs[ratio] = avg_gain[ratio] / avg_loss[ratio]
    out[ratio] = 100.0 - (100.0 / (1.0 + rs[ratio]))
    return pd.Series(out, index=close.index, name="rsi")


def macd(
    close: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> pd.DataFrame:
    """MACD line (EMA_fast - EMA_slow), signal line, and histogram."""
    if not (fast < slow):
        raise ValueError("fast period must be less than slow period")
    macd_line = ema(close, fast) - ema(close, slow)
    signal_line = pd.Series(
        _ema_numpy(macd_line.to_numpy(dtype=float), signal),
        index=close.index,
    )
    hist = macd_line - signal_line
    return pd.DataFrame(
        {"macd": macd_line, "signal": signal_line, "histogram": hist},
        index=close.index,
    )


def bollinger(
    close: pd.Series,
    period: int = 20,
    num_std: float = 2.0,
) -> pd.DataFrame:
    """Bollinger Bands: mid (SMA), upper, and lower.

    Standard deviation uses ddof=0 (population), which matches most charts.
    """
    if period < 1:
        raise ValueError("period must be >= 1")
    mid = sma(close, period)
    std = close.astype(float).rolling(window=period, min_periods=period).std(ddof=0)
    upper = mid + num_std * std
    lower = mid - num_std * std
    return pd.DataFrame(
        {"mid": mid, "upper": upper, "lower": lower},
        index=close.index,
    )


# ---------------------------------------------------------------------------
# Phase 2 indicators: volume, OBV, VWAP, volatility, Fibonacci, S/R, correlation
# ---------------------------------------------------------------------------

def volume_ma(volume: pd.Series, period: int = 20) -> pd.Series:
    """Simple moving average of volume."""
    return sma(volume.astype(float), period)


def volume_spikes(volume: pd.Series, period: int = 20, threshold: float = 2.0) -> pd.Series:
    """True where volume exceeds `threshold` x its trailing average.

    The average uses the *previous* `period` bars (shifted by one), so a
    spike bar does not inflate its own baseline.
    """
    baseline = volume.astype(float).rolling(period, min_periods=period).mean().shift(1)
    return (volume.astype(float) > threshold * baseline).fillna(False)


def obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    """On-Balance Volume: running sum of +volume on up closes, -volume on
    down closes, 0 on unchanged. Starts at 0 on the first bar."""
    direction = np.sign(close.astype(float).diff()).fillna(0.0)
    return (direction * volume.astype(float)).cumsum().rename("obv")


def vwap(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    period: int | None = 20,
) -> pd.Series:
    """Volume-weighted average price using the typical price (H+L+C)/3.

    period=None -> cumulative (anchored at the first bar).
    period=N    -> rolling N-bar VWAP, more useful on daily bars where a
                   session-anchored VWAP is not meaningful.
    """
    tp = (high.astype(float) + low.astype(float) + close.astype(float)) / 3.0
    pv = tp * volume.astype(float)
    vol = volume.astype(float)
    if period is None:
        num, den = pv.cumsum(), vol.cumsum()
    else:
        num = pv.rolling(period, min_periods=period).sum()
        den = vol.rolling(period, min_periods=period).sum()
    return (num / den.replace(0.0, np.nan)).rename("vwap")


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.astype(float).shift(1)
    ranges = pd.concat(
        [
            high.astype(float) - low.astype(float),
            (high.astype(float) - prev_close).abs(),
            (low.astype(float) - prev_close).abs(),
        ],
        axis=1,
    )
    return ranges.max(axis=1, skipna=True).rename("tr")


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Average True Range with Wilder smoothing (SMA-seeded on TR[1..period])."""
    tr = true_range(high, low, close).to_numpy(dtype=float, copy=True)
    tr[0] = np.nan  # first TR has no previous close; mirror RSI convention
    return pd.Series(_wilder_average(tr, period), index=close.index, name="atr")


def historical_volatility(
    close: pd.Series,
    period: int = 20,
    periods_per_year: float = 252.0,
) -> pd.Series:
    """Annualised rolling std of log returns (sample std, ddof=1)."""
    log_ret = np.log(close.astype(float)).diff()
    return (log_ret.rolling(period, min_periods=period).std() * np.sqrt(periods_per_year)).rename("hv")


FIB_RATIOS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)


def fibonacci_levels(
    high: pd.Series,
    low: pd.Series,
    lookback: int = 120,
) -> dict:
    """Fibonacci retracement levels from the swing high/low of the last
    `lookback` bars.

    If the high came after the low, the move is treated as an up-swing and
    levels are measured down from the high (0% = high, 100% = low).
    Otherwise it is a down-swing measured up from the low.
    """
    h = high.astype(float).iloc[-lookback:]
    l = low.astype(float).iloc[-lookback:]
    if h.empty:
        return {"trend": None, "swing_high": None, "swing_low": None, "levels": {}}
    hi_pos, lo_pos = int(np.nanargmax(h.to_numpy())), int(np.nanargmin(l.to_numpy()))
    swing_high, swing_low = float(h.iloc[hi_pos]), float(l.iloc[lo_pos])
    span = swing_high - swing_low
    up = hi_pos >= lo_pos
    levels = {}
    for r in FIB_RATIOS:
        price = swing_high - span * r if up else swing_low + span * r
        levels[f"{r * 100:.1f}%"] = round(price, 6)
    return {
        "trend": "up" if up else "down",
        "swing_high": swing_high,
        "swing_low": swing_low,
        "swing_high_index": int(h.index[hi_pos]) if isinstance(h.index[hi_pos], (int, np.integer)) else str(h.index[hi_pos]),
        "swing_low_index": int(l.index[lo_pos]) if isinstance(l.index[lo_pos], (int, np.integer)) else str(l.index[lo_pos]),
        "levels": levels,
    }


def swing_points(high: pd.Series, low: pd.Series, window: int = 5) -> tuple[pd.Series, pd.Series]:
    """Fractal pivots: a bar is a swing high if its high is the max of the
    `window` bars on each side (a centred 2*window+1 window). Same for lows.
    The last `window` bars cannot be confirmed yet and are never pivots."""
    span = 2 * window + 1
    h, l = high.astype(float), low.astype(float)
    is_high = h == h.rolling(span, center=True, min_periods=span).max()
    is_low = l == l.rolling(span, center=True, min_periods=span).min()
    return is_high.fillna(False), is_low.fillna(False)


def support_resistance(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    window: int = 5,
    tolerance: float = 0.015,
    max_levels: int = 6,
    lookback: int | None = 250,
) -> list[dict]:
    """Cluster swing-high/low prices into horizontal levels.

    Pivots within `tolerance` (fraction of price) of a cluster's mean join
    that cluster. Each level reports its price, number of touches, and
    whether it sits below (support) or above (resistance) the last close.
    Levels are ranked by touches, then by proximity to the last close.
    """
    if lookback:
        high, low, close = high.iloc[-lookback:], low.iloc[-lookback:], close.iloc[-lookback:]
    is_high, is_low = swing_points(high, low, window)
    pivots = sorted(
        list(high[is_high].astype(float)) + list(low[is_low].astype(float))
    )
    clusters: list[list[float]] = []
    for p in pivots:
        if clusters and abs(p - np.mean(clusters[-1])) <= tolerance * np.mean(clusters[-1]):
            clusters[-1].append(p)
        else:
            clusters.append([p])
    last = float(close.iloc[-1])
    levels = [
        {
            "price": round(float(np.mean(c)), 6),
            "touches": len(c),
            "kind": "support" if np.mean(c) < last else "resistance",
            "distance_pct": round((float(np.mean(c)) / last - 1.0) * 100.0, 3),
        }
        for c in clusters
    ]
    levels.sort(key=lambda d: (-d["touches"], abs(d["distance_pct"])))
    return sorted(levels[:max_levels], key=lambda d: d["price"])


def correlation_matrix(
    closes: dict[str, pd.Series],
    method: str = "pearson",
    min_overlap: int = 20,
) -> pd.DataFrame:
    """Correlation of *returns* (not prices) across assets.

    `closes` maps asset name -> close Series indexed by datetime. Series are
    aligned on their common timestamps; pairs with fewer than `min_overlap`
    shared returns come out as NaN.
    """
    frame = pd.DataFrame({k: v.astype(float) for k, v in closes.items()})
    rets = frame.pct_change(fill_method=None)
    return rets.corr(method=method, min_periods=min_overlap)
