"""Vectorised multi-asset / multi-timeframe backtest engine.

Fill model: target position decided at bar t's close is held from bar t+1's
open. Bar returns: entry bar = C/O - 1, held bar = C/C_prev - 1, exit bar
= O/C_prev - 1. A fee of `fee_bps` is charged on every position change.
Long-only, no leverage, rf = 0. Run: python -m analysis.engine
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from analysis.data import list_assets, load_asset
from analysis.strategies import STRATEGIES
from analysis.summary import periods_per_year

ROOT = Path(__file__).resolve().parent.parent


def bar_returns(df: pd.DataFrame, target: pd.Series, fee_bps: float = 10.0) -> tuple[pd.Series, pd.Series]:
    """Strategy per-bar returns (net of fees) and the held position series."""
    pos = target.shift(1).fillna(0.0).astype(float)  # held during bar t
    prev = pos.shift(1).fillna(0.0)
    o, c = df["open"].astype(float), df["close"].astype(float)
    cp = c.shift(1)
    r = pd.Series(0.0, index=df.index)
    enter = (pos == 1) & (prev == 0)
    hold = (pos == 1) & (prev == 1)
    exit_ = (pos == 0) & (prev == 1)
    r[enter] = c[enter] / o[enter] - 1.0
    r[hold] = c[hold] / cp[hold] - 1.0
    r[exit_] = o[exit_] / cp[exit_] - 1.0
    fees = (pos - prev).abs() * fee_bps / 10_000.0
    return (r - fees).fillna(0.0), pos


def _trades(rets: pd.Series, pos: pd.Series) -> list[float]:
    """Compounded return of each round trip (a run of bars that are held or
    the exit bar right after one)."""
    out, cur, active = [], 1.0, False
    prev = 0.0
    for r, p in zip(rets.to_numpy(), pos.to_numpy()):
        if p == 1 or prev == 1:
            cur *= 1.0 + r
            active = True
        if p == 0 and prev == 1:
            out.append(cur - 1.0)
            cur, active = 1.0, False
        prev = p
    if active:
        out.append(cur - 1.0)  # open trade marked to market
    return out


def metrics_from_returns(rets: pd.Series, ppy: float, pos: pd.Series | None = None,
                         trades: list[float] | None = None) -> dict[str, Any]:
    """Sharpe, Sortino, CAGR, max drawdown, win rate, profit factor, exposure."""
    r = rets.astype(float).fillna(0.0)
    n = len(r)
    equity = (1.0 + r).cumprod()
    total = float(equity.iloc[-1] - 1.0) if n else 0.0
    years = n / ppy if ppy else 0
    cagr = float(equity.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 and equity.iloc[-1] > 0 else None
    sd = r.std(ddof=1) if n > 1 else 0.0
    sharpe = float(r.mean() / sd * np.sqrt(ppy)) if sd and sd > 0 else None
    downside = np.sqrt(np.mean(np.minimum(r.to_numpy(), 0.0) ** 2)) if n else 0.0
    sortino = float(r.mean() / downside * np.sqrt(ppy)) if downside > 0 else None
    peak = equity.cummax()
    mdd = float(((equity - peak) / peak).min() * -1) if n else 0.0
    t = trades or []
    wins = [x for x in t if x > 0]
    losses = [x for x in t if x < 0]
    pf = (sum(wins) / abs(sum(losses))) if losses else (None if not wins else float("inf"))
    return {
        "total_return": total, "cagr": cagr, "sharpe": sharpe, "sortino": sortino,
        "max_drawdown": mdd, "trades": len(t),
        "win_rate": (len(wins) / len(t)) if t else None,
        "profit_factor": pf,
        "exposure": float(pos.mean()) if pos is not None and len(pos) else None,
        "bars": n,
    }


def run_strategy(df: pd.DataFrame, strategy: str, kind: str, tf: str, fee_bps: float = 10.0) -> dict[str, Any]:
    name, fn = STRATEGIES[strategy]
    target = fn(df)
    rets, pos = bar_returns(df, target, fee_bps)
    ppy = periods_per_year(kind, tf)
    m = metrics_from_returns(rets, ppy, pos, _trades(rets, pos))
    bh = df["close"].pct_change().fillna(0.0)
    bhm = metrics_from_returns(bh, ppy)
    m.update(buy_hold_return=bhm["total_return"], buy_hold_cagr=bhm["cagr"],
             buy_hold_sharpe=bhm["sharpe"], buy_hold_max_drawdown=bhm["max_drawdown"],
             excess_return=m["total_return"] - bhm["total_return"], strategy=strategy, strategy_name=name)
    m["equity"] = (1.0 + rets).cumprod()
    return m


def run_grid(asset_ids: list[str] | None = None, timeframes: list[str] | None = None,
             strategies: list[str] | None = None, fee_bps: float = 10.0) -> pd.DataFrame:
    """Every asset x timeframe x strategy. Timeframes an asset doesn't
    support (or with < 60 bars) are skipped."""
    rows = []
    assets = [a for a in list_assets() if not asset_ids or a.id in asset_ids]
    for a in assets:
        for tf in (timeframes or a.timeframes):
            if tf not in a.timeframes:
                continue
            df = load_asset(a.id, tf)
            if len(df) < 60:
                continue
            for s in strategies or list(STRATEGIES):
                m = run_strategy(df, s, a.kind, tf, fee_bps)
                m.pop("equity")
                rows.append({"asset": a.id, "kind": a.kind, "synthetic": a.synthetic, "timeframe": tf,
                             "start": str(df.index[0]), "end": str(df.index[-1]), **m})
    return pd.DataFrame(rows)


def to_jsonable(df: pd.DataFrame) -> list[dict[str, Any]]:
    def clean(v: Any) -> Any:
        if isinstance(v, (float, np.floating)):
            return None if np.isnan(v) or np.isinf(v) else float(v)
        if isinstance(v, np.integer):
            return int(v)
        if isinstance(v, np.bool_):
            return bool(v)
        return v
    return [{k: clean(v) for k, v in r.items()} for r in df.to_dict(orient="records")]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Multi-asset backtest grid")
    p.add_argument("--assets", nargs="*")
    p.add_argument("--timeframes", nargs="*")
    p.add_argument("--strategies", nargs="*", choices=list(STRATEGIES))
    p.add_argument("--fee-bps", type=float, default=10.0)
    p.add_argument("--output-dir", default=str(ROOT / "output"))
    a = p.parse_args(argv)
    res = run_grid(a.assets, a.timeframes, a.strategies, a.fee_bps)
    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    res.to_csv(out / "backtest_results.csv", index=False)
    (out / "backtest_results.json").write_text(json.dumps(to_jsonable(res), ensure_ascii=False, indent=1), encoding="utf-8")
    pd.set_option("display.width", 200)
    cols = ["asset", "timeframe", "strategy", "total_return", "buy_hold_return", "sharpe", "max_drawdown", "win_rate", "profit_factor", "trades", "exposure"]
    print(res[cols].round(3).to_string(index=False))
    print(f"\n{len(res)} rows -> {out / 'backtest_results.csv'} (SYN-* assets are synthetic data)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
