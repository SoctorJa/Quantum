"""CLI entry point: read a price CSV, print the latest signal and a
backtest summary, and write the signal feed the trading module will use.

    python -m analysis.run data/sample_prices.csv

Optional flags: --fast, --slow, --rsi-period, --fee-bps, --cash,
--output-dir, --no-chart.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from analysis.backtest import backtest
from analysis.io import load_prices, signal_columns
from analysis.signals import (
    DEFAULT_FAST,
    DEFAULT_RSI_OVERBOUGHT,
    DEFAULT_RSI_OVERSOLD,
    DEFAULT_RSI_PERIOD,
    DEFAULT_SLOW,
    generate_signals,
    strategy_params,
)

ROOT = Path(__file__).resolve().parent.parent


def _fmt_pct(x: float) -> str:
    sign = "+" if x >= 0 else ""
    return f"{sign}{x * 100:.2f}%"


def _latest_row(signals: pd.DataFrame) -> dict[str, Any]:
    row = signals.iloc[-1]
    def _num(val: Any) -> float | None:
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return None
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    return {
        "date": None if pd.isna(row.get("date")) else str(row["date"]),
        "close": _num(row["close"]),
        "sma_fast": _num(row.get("sma_fast")),
        "sma_slow": _num(row.get("sma_slow")),
        "rsi": _num(row.get("rsi")),
        "action": str(row["action"]),
        "reason": str(row["reason"]) if pd.notna(row.get("reason")) else "",
    }


def write_feed(
    signals: pd.DataFrame,
    metrics: dict[str, Any],
    source: Path,
    output_dir: Path,
    params: dict[str, Any],
) -> tuple[Path, Path]:
    """Write output/signals.csv and output/signals.json for the trading module."""
    output_dir.mkdir(parents=True, exist_ok=True)
    feed = signal_columns(signals)
    csv_path = output_dir / "signals.csv"
    json_path = output_dir / "signals.json"
    feed.to_csv(csv_path, index=False)

    def cell(val: Any) -> Any:
        if val is None or (isinstance(val, float) and pd.isna(val)):
            return None
        if hasattr(val, "item"):
            return val.item()
        return val

    rows = [
        {col: cell(rec[col]) for col in feed.columns}
        for rec in feed.to_dict(orient="records")
    ]
    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": str(source),
        "data_note": (
            "If the source CSV is the bundled sample, it is SYNTHETIC "
            "random-walk data, not real market prices."
        ),
        "strategy": params,
        "latest": _latest_row(signals),
        "backtest": {
            "initial_cash": metrics["initial_cash"],
            "final_equity": metrics["final_equity"],
            "total_return": metrics["total_return"],
            "max_drawdown": metrics["max_drawdown"],
            "win_rate": metrics["win_rate"],
            "n_trades": metrics["n_trades"],
            "avg_trade_return": metrics["avg_trade_return"],
            "buy_hold_return": metrics["buy_hold_return"],
            "fee_bps": metrics["fee_bps"],
            "open_position": metrics["open_position"],
            "bars": metrics["bars"],
        },
        "signals": rows,
    }
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return csv_path, json_path


def plot_chart(signals: pd.DataFrame, dest: Path) -> Path | None:
    """Price + SMAs + buy/sell markers, with an RSI subplot. Optional."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return None

    dest.parent.mkdir(parents=True, exist_ok=True)
    frame = signals.copy()
    x = pd.to_datetime(frame["date"]) if "date" in frame.columns else range(len(frame))

    fig, (ax_px, ax_rsi) = plt.subplots(
        2,
        1,
        sharex=True,
        figsize=(11, 7),
        gridspec_kw={"height_ratios": [3, 1]},
    )
    ax_px.plot(x, frame["close"], color="#1f2937", linewidth=1.1, label="Close")
    if "sma_fast" in frame.columns:
        ax_px.plot(x, frame["sma_fast"], color="#2563eb", linewidth=1.0, label="SMA fast")
    if "sma_slow" in frame.columns:
        ax_px.plot(x, frame["sma_slow"], color="#d97706", linewidth=1.0, label="SMA slow")

    buys = frame["action"] == "BUY"
    sells = frame["action"] == "SELL"
    ax_px.scatter(
        x[buys],
        frame.loc[buys, "close"],
        marker="^",
        color="#16a34a",
        s=36,
        zorder=5,
        label="BUY",
    )
    ax_px.scatter(
        x[sells],
        frame.loc[sells, "close"],
        marker="v",
        color="#dc2626",
        s=36,
        zorder=5,
        label="SELL",
    )
    ax_px.set_ylabel("Price")
    ax_px.legend(loc="upper left", frameon=False, fontsize=8)
    ax_px.set_title("Analysis (synthetic sample if using bundled CSV)")
    ax_px.grid(True, alpha=0.25)

    ax_rsi.plot(x, frame["rsi"], color="#7c3aed", linewidth=1.0, label="RSI")
    ax_rsi.axhline(70, color="#dc2626", linewidth=0.7, linestyle="--")
    ax_rsi.axhline(30, color="#16a34a", linewidth=0.7, linestyle="--")
    ax_rsi.set_ylim(0, 100)
    ax_rsi.set_ylabel("RSI")
    ax_rsi.grid(True, alpha=0.25)

    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(dest, dpi=120)
    plt.close(fig)
    return dest


def print_summary(
    latest: dict[str, Any],
    metrics: dict[str, Any],
    csv_path: Path,
    json_path: Path,
    chart_path: Path | None,
    source: Path,
) -> None:
    rsi_val = latest["rsi"]
    rsi_txt = "n/a" if rsi_val is None else f"{rsi_val:.2f}"
    close_txt = "n/a" if latest["close"] is None else f"{latest['close']:.2f}"
    print(f"Source : {source}")
    print("Note   : If this is data/sample_prices.csv, the series is SYNTHETIC.")
    print()
    print("Latest signal")
    print(f"  date   : {latest['date']}")
    print(f"  close  : {close_txt}")
    print(f"  action : {latest['action']}")
    print(f"  RSI    : {rsi_txt}")
    if latest["reason"]:
        print(f"  reason : {latest['reason']}")
    print()
    print("Backtest (long-only, fill at next open, marked to last close)")
    print(f"  bars            : {metrics['bars']}")
    print(f"  starting cash   : {metrics['initial_cash']:,.2f}")
    print(f"  final equity    : {metrics['final_equity']:,.2f}")
    print(f"  total return    : {_fmt_pct(metrics['total_return'])}")
    print(f"  max drawdown    : {metrics['max_drawdown'] * 100:.2f}%")
    print(f"  closed trades   : {metrics['n_trades']}")
    print(f"  win rate        : {metrics['win_rate'] * 100:.1f}%")
    print(f"  avg trade return: {_fmt_pct(metrics['avg_trade_return'])}")
    print(f"  buy-and-hold    : {_fmt_pct(metrics['buy_hold_return'])}")
    print(f"  fees            : {metrics['fee_bps']:g} bps per side")
    print(f"  open position   : {metrics['open_position']}")
    print()
    print(f"Wrote signal feed : {csv_path}")
    print(f"                    {json_path}")
    if chart_path:
        print(f"Wrote chart       : {chart_path}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the analysis module on an OHLCV CSV and write a signal feed."
    )
    parser.add_argument(
        "csv",
        nargs="?",
        default=str(ROOT / "data" / "sample_prices.csv"),
        help="Path to a price CSV (default: data/sample_prices.csv)",
    )
    parser.add_argument("--fast", type=int, default=DEFAULT_FAST)
    parser.add_argument("--slow", type=int, default=DEFAULT_SLOW)
    parser.add_argument("--rsi-period", type=int, default=DEFAULT_RSI_PERIOD)
    parser.add_argument("--rsi-overbought", type=float, default=DEFAULT_RSI_OVERBOUGHT)
    parser.add_argument("--rsi-oversold", type=float, default=DEFAULT_RSI_OVERSOLD)
    parser.add_argument("--fee-bps", type=float, default=10.0)
    parser.add_argument("--cash", type=float, default=100_000.0)
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "output"),
        help="Directory for signals.csv, signals.json, and chart.png",
    )
    parser.add_argument("--no-chart", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    source = Path(args.csv).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()

    prices = load_prices(source)
    signals = generate_signals(
        prices,
        fast=args.fast,
        slow=args.slow,
        rsi_period=args.rsi_period,
        rsi_overbought=args.rsi_overbought,
        rsi_oversold=args.rsi_oversold,
    )
    result = backtest(signals, initial_cash=args.cash, fee_bps=args.fee_bps)
    params = strategy_params(
        fast=args.fast,
        slow=args.slow,
        rsi_period=args.rsi_period,
        rsi_overbought=args.rsi_overbought,
        rsi_oversold=args.rsi_oversold,
    )
    csv_path, json_path = write_feed(
        signals, result["metrics"], source, output_dir, params
    )
    chart_path = None
    if not args.no_chart:
        chart_path = plot_chart(signals, output_dir / "chart.png")

    print_summary(
        _latest_row(signals),
        result["metrics"],
        csv_path,
        json_path,
        chart_path,
        source,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
