"""Long-only, all-in / all-out backtest for the SMA + RSI signal stream.

Fill rule: a signal on bar t is filled at bar t+1's open (falls back to
that bar's close if open is missing). This avoids same-bar look-ahead.

Position rule: at most one long position. A BUY while already long is
ignored; a SELL while flat is ignored. Equity is marked to the close on
every bar. An open position at the end of the series is marked to the
last close (not force-sold); closed-trade stats only count completed
round trips.
"""

from __future__ import annotations

from typing import Any

import pandas as pd


def _max_drawdown(equity: pd.Series) -> float:
    """Largest peak-to-trough decline as a positive fraction (0.2 = 20%)."""
    if equity.empty:
        return 0.0
    peak = equity.cummax()
    # Guard against a zero peak so we never divide by zero.
    dd = (equity - peak) / peak.mask(peak == 0)
    min_dd = dd.min()
    if pd.isna(min_dd):
        return 0.0
    return float(-min_dd)


def backtest(
    signals: pd.DataFrame,
    initial_cash: float = 100_000.0,
    fee_bps: float = 10.0,
) -> dict[str, Any]:
    """Run a long-only backtest.

    Parameters
    ----------
    signals:
        Output of `generate_signals`. Needs `close` and `action`, plus
        `open` for next-open fills. A `date` column is kept on the equity
        curve when present.
    initial_cash:
        Starting cash in account currency.
    fee_bps:
        Combined commission + slippage, in basis points, charged on each
        fill's notional. 10 bps = 0.10% per side.

    Returns a dict with keys `equity_curve` (DataFrame), `trades`
    (DataFrame of closed round trips), and `metrics` (dict).
    """
    if initial_cash <= 0:
        raise ValueError("initial_cash must be positive")
    if fee_bps < 0:
        raise ValueError("fee_bps must be >= 0")
    if "close" not in signals.columns or "action" not in signals.columns:
        raise ValueError("signals must contain 'close' and 'action' columns")

    fee_rate = fee_bps / 10_000.0
    frame = signals.reset_index(drop=True)
    n = len(frame)
    has_open = "open" in frame.columns
    has_date = "date" in frame.columns

    cash = float(initial_cash)
    shares = 0.0
    entry_fill = 0.0
    entry_fee = 0.0
    entry_date = None
    entry_bar = None
    pending: str | None = None  # "BUY" or "SELL" to fill on this bar's open

    records: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []

    for i in range(n):
        row = frame.iloc[i]
        close = float(row["close"])
        if has_open and pd.notna(row["open"]):
            fill_price = float(row["open"])
        else:
            fill_price = close
        date = row["date"] if has_date else i

        if pending == "BUY" and shares == 0 and fill_price > 0:
            entry_fee = cash * fee_rate
            spend = cash - entry_fee
            shares = spend / fill_price
            entry_fill = fill_price
            entry_date = date
            entry_bar = i
            cash = 0.0
        elif pending == "SELL" and shares > 0 and fill_price > 0:
            gross = shares * fill_price
            exit_fee = gross * fee_rate
            proceeds = gross - exit_fee
            cost = shares * entry_fill + entry_fee
            pnl = proceeds - cost
            ret = (proceeds / cost) - 1.0 if cost else 0.0
            trades.append(
                {
                    "entry_date": entry_date,
                    "exit_date": date,
                    "entry_bar": entry_bar,
                    "exit_bar": i,
                    "entry_price": entry_fill,
                    "exit_price": fill_price,
                    "shares": shares,
                    "pnl": pnl,
                    "return": ret,
                    "fees": entry_fee + exit_fee,
                }
            )
            cash = proceeds
            shares = 0.0
            entry_fill = 0.0
            entry_fee = 0.0
            entry_date = None
            entry_bar = None

        pending = None
        action = str(row["action"]).upper() if pd.notna(row["action"]) else "HOLD"
        if action == "BUY" and shares == 0:
            pending = "BUY"
        elif action == "SELL" and shares > 0:
            pending = "SELL"

        equity = cash + shares * close
        records.append(
            {
                "date": date,
                "close": close,
                "cash": cash,
                "shares": shares,
                "equity": equity,
                "action": action,
            }
        )

    # A signal on the last bar stays pending: it appears in the signal feed
    # but has no fill in this backtest (there is no next bar).
    equity_curve = pd.DataFrame.from_records(records)
    trades_df = pd.DataFrame.from_records(trades)

    final_equity = float(equity_curve["equity"].iloc[-1]) if n else float(initial_cash)
    total_return = final_equity / initial_cash - 1.0
    max_dd = _max_drawdown(equity_curve["equity"]) if n else 0.0

    if trades_df.empty:
        n_trades = 0
        win_rate = 0.0
        avg_trade_return = 0.0
    else:
        n_trades = int(len(trades_df))
        wins = int((trades_df["pnl"] > 0).sum())
        win_rate = wins / n_trades
        avg_trade_return = float(trades_df["return"].mean())

    # Buy-and-hold: buy at the first close, hold to the last close, one
    # entry fee, marked to market (no exit fee), matching an open long.
    first_close = float(frame["close"].iloc[0]) if n else 0.0
    last_close = float(frame["close"].iloc[-1]) if n else 0.0
    if first_close > 0 and n:
        bh_shares = (initial_cash * (1.0 - fee_rate)) / first_close
        bh_equity = bh_shares * last_close
        bh_return = bh_equity / initial_cash - 1.0
    else:
        bh_return = 0.0

    metrics = {
        "initial_cash": initial_cash,
        "final_equity": final_equity,
        "total_return": total_return,
        "max_drawdown": max_dd,
        "win_rate": win_rate,
        "n_trades": n_trades,
        "avg_trade_return": avg_trade_return,
        "buy_hold_return": bh_return,
        "fee_bps": fee_bps,
        "open_position": bool(shares > 0),
        "bars": n,
    }
    return {"equity_curve": equity_curve, "trades": trades_df, "metrics": metrics}
