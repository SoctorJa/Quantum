"""Static PNG of the dashboard chart (for environments without a browser).

    venv/bin/python -m analysis.plots BINANCE-BTC-USDT 4h
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from analysis.data import get_asset, load_asset
from analysis.indicators import fibonacci_levels, support_resistance
from analysis.mtf import mtf_analysis
from analysis.strategies import composite
from analysis.summary import compute_indicators, consolidated_summary

ROOT = Path(__file__).resolve().parent.parent
BG, PANEL, GRID, TXT, UP, DN = "#0d1117", "#161b22", "#1f2733", "#c9d1d9", "#26a69a", "#ef5350"


def render(asset_id: str, tf: str, bars: int = 250, dest: Path | None = None) -> Path:
    a = get_asset(asset_id)
    df = load_asset(asset_id, tf)
    x = compute_indicators(df, a.kind, tf)
    pos = composite(x)
    summ = consolidated_summary(df, a.kind, tf, mtf_analysis(load_asset(asset_id), a.kind, a.base_timeframe))
    fib = fibonacci_levels(df["high"], df["low"], lookback=min(120, len(df)))
    sr = support_resistance(df["high"], df["low"], df["close"])
    x, pos = x.iloc[-bars:], pos.iloc[-bars:]
    i = np.arange(len(x))
    plt.rcParams.update({"axes.facecolor": PANEL, "figure.facecolor": BG, "text.color": TXT, "axes.labelcolor": TXT,
                         "xtick.color": TXT, "ytick.color": TXT, "axes.edgecolor": GRID, "font.size": 8})
    fig, axes = plt.subplots(4, 1, figsize=(13, 9), sharex=True, gridspec_kw={"height_ratios": [4, 1.2, 1, 1]})
    ax, axv, axr, axm = axes
    up = x["close"] >= x["open"]
    col = np.where(up, UP, DN)
    ax.vlines(i, x["low"], x["high"], color=col, linewidth=0.7)
    ax.bar(i, (x["close"] - x["open"]).abs().clip(lower=x["close"] * 1e-4), bottom=np.minimum(x["open"], x["close"]),
           color=col, width=0.7)
    for k, c in (("sma20", "#f0b429"), ("sma50", "#ff8a3d"), ("sma200", "#b07cff")):
        ax.plot(i, x[k], color=c, lw=1, label=k.upper())
    ax.fill_between(i, x["bb_lower"], x["bb_upper"], color="#4f8cff", alpha=0.08, label="Bollinger")
    for k, v in fib["levels"].items():
        ax.axhline(v, color="#f0b429", lw=0.6, ls=":", alpha=0.7)
        ax.text(len(x) + 1, v, f"Fib {k}", fontsize=6, color="#f0b429", va="center")
    for lv in sr:
        ax.axhline(lv["price"], color=UP if lv["kind"] == "support" else DN, lw=0.9, alpha=0.6)
    d = pos.diff().fillna(0).to_numpy()
    ax.scatter(i[d > 0], x["low"].to_numpy()[d > 0] * 0.995, marker="^", color=UP, s=40, zorder=5, label="BUY (composite)")
    ax.scatter(i[d < 0], x["high"].to_numpy()[d < 0] * 1.005, marker="v", color=DN, s=40, zorder=5, label="SELL (composite)")
    tag = "SYNTHETIC DATA" if a.synthetic else f"real data · {a.source}"
    ax.set_title(f"{asset_id} · {tf} · {tag} · composite score {summ['score']:+.1f} ({summ['label']})", color=TXT, fontsize=10)
    ax.legend(loc="upper left", fontsize=7, facecolor=PANEL, edgecolor=GRID, ncol=4)
    axv.bar(i, x["volume"], color=col, alpha=0.6, width=0.8)
    axv.plot(i, x["vol_ma"], color="#f0b429", lw=0.9)
    axo = axv.twinx(); axo.plot(i, x["obv"], color="#4fd1c5", lw=0.9); axo.tick_params(colors=TXT, labelsize=6)
    axv.set_ylabel("Vol / OBV")
    axr.plot(i, x["rsi"], color="#b07cff", lw=1); axr.axhline(70, color=DN, ls="--", lw=0.6); axr.axhline(30, color=UP, ls="--", lw=0.6)
    axr.set_ylim(0, 100); axr.set_ylabel("RSI")
    axm.bar(i, x["macd_hist"], color=np.where(x["macd_hist"] >= 0, UP, DN), width=0.8)
    axm.plot(i, x["macd"], color="#4f8cff", lw=1); axm.plot(i, x["macd_signal"], color="#ff8a3d", lw=1); axm.set_ylabel("MACD")
    ticks = np.linspace(0, len(x) - 1, 8).astype(int)
    axm.set_xticks(ticks); axm.set_xticklabels([str(x.index[t])[:16] for t in ticks], rotation=0, fontsize=7)
    for a_ in axes:
        a_.grid(color=GRID, lw=0.5)
    fig.tight_layout()
    dest = dest or ROOT / "output" / f"chart_{asset_id}_{tf}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(dest, dpi=110)
    plt.close(fig)
    return dest


if __name__ == "__main__":
    asset = sys.argv[1] if len(sys.argv) > 1 else "BINANCE-BTC-USDT"
    tf = sys.argv[2] if len(sys.argv) > 2 else "4h"
    print(render(asset, tf))
