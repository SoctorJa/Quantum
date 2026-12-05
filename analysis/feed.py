"""Multi-asset signal feed (output/signals.json, schema v2).

Backward compatible with phase 1: the top-level fields generated_at, source,
data_note, strategy, latest, backtest, signals are produced exactly as before
(phase-1 SMA/RSI strategy on the *primary* asset). New optional fields:
schema_version, assets{...}, data_sources{...}.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from analysis.backtest import backtest
from analysis.mtf import mtf_analysis
from analysis.signals import generate_signals, strategy_params
from analysis.summary import BARS_PER_DAY, consolidated_summary


def _clean(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, (np.floating, float)):
        return None if np.isnan(v) or np.isinf(v) else float(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    return v


def asset_entry(asset_id: str, df_base: pd.DataFrame, df_sig: pd.DataFrame, meta: dict[str, Any]) -> dict[str, Any]:
    """Compact per-asset signal context consumed by the execution engine."""
    kind, tf, base_tf = meta["kind"], meta["signal_tf"], meta.get("base_tf", "1d")
    mtf = mtf_analysis(df_base, kind, base_tf)
    s = consolidated_summary(df_sig, kind, tf, mtf)
    rd = s["readings"]
    # Window for stop/take-profit triggers: last 24h of base bars (crypto) or last bar (stocks).
    recent = df_base.loc[df_base.index > df_base.index[-1] - pd.Timedelta(hours=24)] if kind == "crypto" else df_base.iloc[-1:]
    reason = "; ".join(f"{v['name']}: {v['reason']}" for v in s["votes"] if v["vote"] not in (None, 0))
    return _clean({
        "asset": asset_id, "kind": kind, "timeframe": tf, "date": s["date"],
        "action": s["action"], "label": s["label"], "label_zh": s["label_zh"], "score": s["score"],
        "close": s["close"], "high": rd["high"], "low": rd["low"],
        "recent_high": float(recent["high"].max()), "recent_low": float(recent["low"].min()),
        "atr": rd["atr"], "atr_pct": rd["atr_pct"], "rsi": rd["rsi"], "macd_hist": rd["macd_hist"],
        "hv_annual": rd["hv_annual"], "avg_volume": rd["avg_volume_20"], "bars_per_day": BARS_PER_DAY.get(tf, 1),
        "mtf_bias": mtf["bias"], "mtf_agreement": mtf["agreement"],
        "venue": meta.get("venue", "default"), "instrument": meta.get("instrument", "spot"),
        "exchange": meta.get("exchange"), "symbol": meta.get("symbol"), "perp_symbol": meta.get("perp_symbol"),
        "synthetic": bool(meta.get("synthetic")), "source": meta.get("source"),
        "data_status": meta.get("data_status"), "reason": reason,
        "votes": [{k: v[k] for k in ("key", "name", "vote", "reason")} for v in s["votes"]],
    })


def build_feed(primary_id: str, primary_df: pd.DataFrame, assets: dict[str, dict[str, Any]],
               generated_at: str, source_note: str, data_sources: dict[str, Any]) -> dict[str, Any]:
    """Phase-1 compatible top level + v2 extras."""
    prices = primary_df.reset_index().rename(columns={"index": "date"})
    prices["date"] = prices["date"].astype(str)
    sig = generate_signals(prices)
    bt = backtest(sig)["metrics"]
    last = sig.iloc[-1]
    rows = []
    for rec in sig[["date", "open", "high", "low", "close", "volume", "sma_fast", "sma_slow", "rsi", "action", "reason"]].to_dict(orient="records"):
        rows.append(_clean(rec))
    any_syn = any(a.get("synthetic") for a in assets.values())
    return _clean({
        "generated_at": generated_at,
        "source": source_note,
        "data_note": ("Some assets use SYNTHETIC data (see assets[*].synthetic / data_sources)." if any_syn
                      else "All assets use real market data."),
        "strategy": strategy_params(),
        "latest": {"date": str(last["date"]), "close": float(last["close"]), "sma_fast": last["sma_fast"],
                   "sma_slow": last["sma_slow"], "rsi": last["rsi"], "action": str(last["action"]),
                   "reason": str(last["reason"] or "")},
        "backtest": {k: bt[k] for k in ("initial_cash", "final_equity", "total_return", "max_drawdown", "win_rate",
                                         "n_trades", "avg_trade_return", "buy_hold_return", "fee_bps",
                                         "open_position", "bars")},
        "signals": rows,
        "schema_version": 2,
        "primary_asset": primary_id,
        "assets": assets,
        "data_sources": data_sources,
    })
