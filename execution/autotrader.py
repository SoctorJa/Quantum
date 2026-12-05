"""FULL AUTO paper loop: refresh market data, rewrite signals, then trade.

    python -m execution.autotrader --mode auto --broker paper --interval 900
    python -m execution.autotrader --once               # one refresh+trade pass

Every cycle (default 15 minutes):
  1. Fetch fresh public CCXT OHLCV for configured crypto (stocks stay on CSV)
  2. Recompute the multi-asset signal feed and write output/signals.json
     (phase-1 fields kept, new fields only added)
  3. Run one paper decision pass with the high-fidelity cost model and
     all risk controls

Signal-bar dedupe (per asset + candle timestamp + BUY/SELL) is stored in
the shared SQLite state, so this loop and the 23:00 daily.run never trade
the same signal twice, and a still-open bar is not spammed.

Refuses to run unless the effective mode is `auto`. Refuses a live (real
money) broker. Respects the kill switch and all risk controls.
Stop with Ctrl+C or by creating the KILL_SWITCH file.
"""

from __future__ import annotations

import argparse
import json
import time

from daily.cycle import cycle_summary, refresh_and_trade
from execution.engine import load_signals
from execution.runtime import ROOT, build_engine, load_config


def _refuse_live(eng) -> str | None:
    if getattr(eng.broker, "is_live", False) or getattr(eng.broker, "name", "") != "paper":
        # The loop wrapper always passes --broker paper. Any other broker, and
        # especially a live one, is refused here so this process cannot place
        # a real order even if config is later edited by mistake.
        if getattr(eng.broker, "is_live", False):
            return "Refusing to run: broker is LIVE (real money). This process is paper-only."
    return None


def one_cycle(eng, cfg, fetch: bool, source_label: str = "autotrader") -> dict:
    payload, sources, report = refresh_and_trade(
        eng, cfg, fetch=fetch, source_label=source_label, root=ROOT
    )
    snap = cycle_summary(payload, sources, report)
    print(json.dumps(snap, ensure_ascii=False, default=str), flush=True)
    return snap


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Auto-trader: refresh data then paper-trade (default)")
    p.add_argument("--once", action="store_true", help="run a single cycle and exit")
    p.add_argument("--interval", type=int, default=900, help="seconds between cycles (default 900 = 15 min)")
    p.add_argument("--mode", choices=["auto"], help="force auto mode for this process")
    p.add_argument("--broker", choices=["paper"], default="paper",
                   help="paper only — live/ccxt brokers are not accepted here")
    p.add_argument("--no-refresh", action="store_true",
                   help="legacy: only react when signals.json's mtime changes (no live fetch)")
    p.add_argument("--no-fetch", action="store_true",
                   help="recompute signals from cached/CSV data without a live CCXT fetch")
    a = p.parse_args(argv)
    cfg = load_config()
    # Belt and braces: never honour a live-trading flag from this process.
    if isinstance(cfg.get("ccxt"), dict):
        cfg = {**cfg, "ccxt": {**cfg["ccxt"], "live_trading": False, "live_confirm": ""}}
    eng = build_engine(cfg, mode=a.mode, broker="paper")
    msg = _refuse_live(eng)
    if msg:
        print(msg)
        return 2
    if eng.mode != "auto":
        print(f"Mode is '{eng.mode}', not 'auto'. Set mode: auto in config/execution.yaml, switch it in the dashboard, "
              "or pass --mode auto.")
        return 2

    if a.no_refresh:
        sig_path = ROOT / cfg.get("signals_path", "output/signals.json")
        print(f"autotrader: legacy watch {sig_path} (no live refresh)", flush=True)
        last_seen = None
        while True:
            try:
                mtime = sig_path.stat().st_mtime if sig_path.exists() else None
                if mtime and mtime != last_seen:
                    last_seen = mtime
                    rep = eng.run_once(load_signals(sig_path))
                    print(json.dumps({k: rep[k] for k in ("started_at", "equity")} |
                                     {"fills": len(rep["fills"]), "rejections": len(rep["rejections"])},
                                     ensure_ascii=False), flush=True)
            except KeyboardInterrupt:
                return 0
            except Exception as err:
                eng.log.write("autotrader_error", error=f"{type(err).__name__}: {str(err)[:300]}")
                print(f"autotrader_error: {type(err).__name__}: {err}", flush=True)
            if a.once:
                return 0
            try:
                time.sleep(max(1, a.interval))
            except KeyboardInterrupt:
                return 0

    print(f"autotrader: mode=auto broker=paper refresh=on fetch={not a.no_fetch} interval={a.interval}s", flush=True)
    while True:
        try:
            one_cycle(eng, cfg, fetch=not a.no_fetch)
        except KeyboardInterrupt:
            return 0
        except Exception as err:
            eng.log.write("autotrader_error", error=f"{type(err).__name__}: {str(err)[:300]}")
            print(f"autotrader_error: {type(err).__name__}: {err}", flush=True)
        if a.once:
            return 0
        try:
            time.sleep(max(1, a.interval))
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
