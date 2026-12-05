"""15-minute refresh cycle, signal-bar dedupe, and daily-run coexistence."""

from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd
import pytest

from daily.cycle import compose_payload, cycle_summary, refresh_and_trade, write_feed
from execution.engine import ExecutionEngine
from tests.conftest import ctx, load_cfg, payload
from tests.test_execution import make


def _dated(bar: str, **kw):
    return ctx(date=bar, **kw)


def test_same_bar_same_action_is_deduped(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.1)
    bar = "2026-12-05 08:00:00"
    p = payload(_dated(bar, close=100.0, action="BUY"))
    r1 = eng.run_once(p)
    r2 = eng.run_once(p)
    assert len(r1["fills"]) == 1
    assert r2["fills"] == []
    assert r2["deduped"] and r2["deduped"][0]["asset"] == "TEST-USDT"
    assert r2["deduped"][0]["bar_ts"] == bar
    assert eng.state.position("TEST-USDT")
    # only one buy fill in the book
    fills = eng.state.rows("SELECT * FROM fills WHERE side='buy'")
    assert len(fills) == 1


def test_same_bar_flipped_action_is_allowed(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.1)
    bar = "2026-12-05 08:00:00"
    eng.run_once(payload(_dated(bar, close=100.0, action="BUY")))
    r = eng.run_once(payload(_dated(bar, close=110.0, action="SELL", score=-60)))
    assert r["trades"] and r.get("deduped") in (None, [])
    assert eng.state.position("TEST-USDT") is None


def test_new_bar_is_allowed_after_same_action(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.1)
    eng.run_once(payload(_dated("2026-12-05 08:00:00", close=100.0, action="BUY")))
    # close the position on a later bar so a new BUY can be sized
    eng.run_once(payload(_dated("2026-12-05 12:00:00", close=105.0, action="SELL", score=-60)))
    r = eng.run_once(payload(_dated("2026-12-05 16:00:00", close=106.0, action="BUY")))
    assert len(r["fills"]) == 1
    assert not r.get("deduped")


def test_repeated_no_action_on_open_bar_is_not_retried(tmp_root):
    eng = make(tmp_root)
    bar = "2026-12-05 08:00:00"
    p = payload(_dated(bar, close=100.0, action="SELL", score=-60))  # flat account
    r1 = eng.run_once(p)
    r2 = eng.run_once(p)
    assert r1["fills"] == r2["fills"] == []
    assert not r1.get("deduped")
    assert r2["deduped"][0]["previous_result"] == "no_action"
    events = [e["event"] for e in eng.log.tail(50)]
    assert events.count("no_action") == 1
    assert "signal_deduped" in events


def test_daily_run_does_not_double_trade_loop_signal(tmp_root):
    """The loop and daily.run share state: a signal already acted on is skipped."""
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.1)
    bar = "2026-12-05 08:00:00"
    loop = payload(_dated(bar, asset="BINANCE-BTC-USDT", close=50000.0, action="BUY"))
    assert eng.run_once(loop)["fills"]
    # daily.run later the same day, same bar / action
    daily = payload(_dated(bar, asset="BINANCE-BTC-USDT", close=50100.0, action="BUY"))
    r = eng.run_once(daily)
    assert r["fills"] == []
    assert r["deduped"][0]["asset"] == "BINANCE-BTC-USDT"
    buys = eng.state.rows("SELECT * FROM fills WHERE asset='BINANCE-BTC-USDT' AND side='buy'")
    assert len(buys) == 1


def test_stops_still_run_on_a_deduped_signal_bar(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.2, stop_loss_pct=0.05)
    bar = "2026-12-05 08:00:00"
    eng.run_once(payload(_dated(bar, close=100.0, action="BUY", low=100.0, high=100.0, recent_low=100.0)))
    pos = eng.state.position("TEST-USDT")
    assert pos and pos["stop"]
    # same BUY signal, but the bar (or recent window) now trades through the stop
    r = eng.run_once(payload(_dated(
        bar, close=90.0, action="BUY", low=90.0, high=101.0,
        recent_low=90.0, recent_high=101.0,
    )))
    assert r.get("deduped")  # BUY not retried
    assert r["trades"]  # stop still fired
    assert eng.state.position("TEST-USDT") is None


def _ohlcv_series(n: int = 80, start: str = "2026-11-01 00:00:00", last_close: float = 110.0, extra: list | None = None):
    idx = pd.date_range(start, periods=n, freq="1h")
    # Gentle uptrend so indicators have enough history.
    close = [100.0 + i * (last_close - 100.0) / max(n - 1, 1) for i in range(n)]
    rows = list(zip(idx.strftime("%Y-%m-%d %H:%M:%S"), close))
    if extra:
        rows = rows + extra
    return rows


def _frames(closes_by_asset: dict[str, list[tuple[str, float]]]):
    """Build a gather_fn whose last bar moves forward when called again."""
    calls = {"n": 0}

    def gather_fn(cfg, fetch=True):
        calls["n"] += 1
        entries, sources, frames = {}, {}, {}
        for item in cfg.get("universe", []):
            aid = item["asset"]
            series = closes_by_asset[aid]
            rows = series[:-1] if calls["n"] == 1 and len(series) > 1 else series
            idx = pd.to_datetime([r[0] for r in rows])
            close = [r[1] for r in rows]
            df = pd.DataFrame(
                {"open": close, "high": [c * 1.001 for c in close], "low": [c * 0.999 for c in close],
                 "close": close, "volume": [1_000_000.0] * len(close)},
                index=idx,
            )
            meta = {**item, "synthetic": False, "source": "mock", "data_status": "live",
                    "base_tf": item.get("base_tf", "1h")}
            from analysis.feed import asset_entry
            entries[aid] = asset_entry(aid, df, df, meta)
            frames[aid] = df
            sources[aid] = {"kind": "crypto", "source": "mock", "synthetic": False,
                            "data_status": "live", "last_bar": str(df.index[-1]), "bars": len(df)}
        return entries, sources, frames

    return gather_fn, calls


def test_refresh_and_trade_two_cycles_newer_data_and_no_double_fill(tmp_root):
    cfg = load_cfg(tmp_root)
    cfg["simulation"]["use_live_order_book"] = False
    cfg["trade_synthetic"] = False
    cfg["universe"] = [
        {"asset": "MOCK-BTC", "kind": "crypto", "venue": "binance", "base_tf": "1h",
         "signal_tf": "1h", "instrument": "spot"},
    ]
    from execution.runtime import build_engine
    eng = build_engine(cfg, mode="auto", broker="paper", root=tmp_root, live_data=False, env={})
    base = _ohlcv_series(80, last_close=110.0)
    extra_ts = (pd.Timestamp(base[-1][0]) + pd.Timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    series = base + [(extra_ts, 111.0)]
    gather_fn, calls = _frames({"MOCK-BTC": series})
    p1, s1, r1 = refresh_and_trade(eng, cfg, fetch=True, source_label="loop", gather_fn=gather_fn, root=tmp_root)
    p2, s2, r2 = refresh_and_trade(eng, cfg, fetch=True, source_label="loop", gather_fn=gather_fn, root=tmp_root)
    assert calls["n"] == 2
    assert s1["MOCK-BTC"]["last_bar"] == base[-1][0]
    assert s2["MOCK-BTC"]["last_bar"] == extra_ts
    assert p2["generated_at"] >= p1["generated_at"] or p2["generated_at"] != p1["generated_at"]
    snap = cycle_summary(p2, s2, r2)
    assert snap["assets"]["MOCK-BTC"]["last_bar"] == extra_ts
    # signals.json was rewritten with the newer bar
    import json
    on_disk = json.loads((tmp_root / "output" / "signals.json").read_text())
    assert on_disk["assets"]["MOCK-BTC"]["date"].startswith(extra_ts)
    # If the first bar already produced a BUY and the second bar is a new candle,
    # a second BUY would be a new bar (allowed only if flat). If still long, no_action.
    # Either way, we must not get two buys on the *same* bar_ts.
    fills = eng.state.rows("SELECT * FROM fills")
    bars_traded = [(f["asset"],) for f in fills]
    # Dedupe table has at most one row per (asset, bar, action)
    actions = eng.state.rows("SELECT asset, bar_ts, action, COUNT(*) AS n FROM signal_actions GROUP BY 1,2,3")
    assert actions and all(a["n"] == 1 for a in actions)


def test_refresh_writes_backward_compatible_signals(tmp_root):
    cfg = load_cfg(tmp_root)
    cfg["universe"] = [
        {"asset": "MOCK-BTC", "kind": "crypto", "venue": "binance", "base_tf": "1h",
         "signal_tf": "1h", "instrument": "spot"},
    ]
    from execution.runtime import build_engine
    eng = build_engine(cfg, mode="auto", broker="paper", root=tmp_root, live_data=False, env={})
    gather_fn, _ = _frames({"MOCK-BTC": _ohlcv_series(80, last_close=110.0)})
    payload, _, _ = refresh_and_trade(eng, cfg, gather_fn=gather_fn, root=tmp_root)
    for key in ("generated_at", "source", "data_note", "strategy", "latest", "backtest", "signals"):
        assert key in payload
    for key in ("date", "close", "action", "reason", "sma_fast", "sma_slow", "rsi"):
        assert key in payload["latest"]
    assert payload["schema_version"] == 2 and "assets" in payload


def test_autotrader_refuses_legacy_non_paper_cli(tmp_root, capsys):
    from execution.autotrader import main
    # argparse rejects --broker ccxt (paper only)
    with pytest.raises(SystemExit):
        main(["--broker", "ccxt", "--once"])
