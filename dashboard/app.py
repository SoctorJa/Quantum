"""Local dashboard: FastAPI backend + static HTML/JS (Lightweight Charts via CDN).

    venv/bin/python -m dashboard.app          # http://localhost:8000
    venv/bin/python -m dashboard.app --port 8001 --host 127.0.0.1

Binds to 127.0.0.1 by default (local only). Analysis endpoints read the CSVs in
data/; execution endpoints act on the local PAPER account (state/paper.sqlite)
unless config/execution.yaml selects another broker.
"""

from __future__ import annotations

import argparse
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from analysis import data as data_mod
from analysis.engine import run_grid, to_jsonable
from analysis.indicators import correlation_matrix, fibonacci_levels, support_resistance
from analysis.mtf import mtf_analysis
from analysis.strategies import STRATEGIES, composite
from analysis.summary import compute_indicators, consolidated_summary

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
MAX_BARS = 1500


def _clean(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, (float, np.floating)):
        return None if np.isnan(v) or np.isinf(v) else float(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, np.bool_):
        return bool(v)
    if isinstance(v, pd.Timestamp):
        return str(v)
    return v


def _series(idx_s: list[int], s: pd.Series) -> list[dict[str, float]]:
    return [{"time": t, "value": float(v)} for t, v in zip(idx_s, s.to_numpy()) if v is not None and not np.isnan(v)]


def create_app(root: Path | None = None, live_data: bool = True) -> FastAPI:
    root = Path(root) if root else ROOT
    data_dir = root / "data"
    # Built-in OpenTelemetry hooks are disabled: not needed for a local tool, and
    # some fastapi/opentelemetry version combinations crash on every request.
    try:
        app = FastAPI(title="个人量化分析与交易系统", version="2.0",
                      telemetry={"tracing": False, "metrics": False, "logs": False})
    except TypeError:  # older FastAPI without the telemetry parameter
        app = FastAPI(title="个人量化分析与交易系统", version="2.0")

    def asset_or_404(asset_id: str):
        try:
            return data_mod.get_asset(asset_id, data_dir)
        except KeyError:
            raise HTTPException(404, f"unknown asset {asset_id}")

    def frame(asset_id: str, tf: str | None):
        a = asset_or_404(asset_id)
        try:
            return a, data_mod.load_asset(asset_id, tf, data_dir)
        except ValueError as e:
            raise HTTPException(400, str(e))

    def engine():
        from execution.runtime import build_engine, load_config
        cfg = load_config(root / "config" / "execution.yaml")
        return build_engine(cfg, root=root, live_data=live_data)

    def signals_payload() -> dict[str, Any]:
        p = root / "output" / "signals.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    # ---------------------------------------------------------------- pages
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        return {"ok": True, "assets": len(data_mod.list_assets(data_dir))}

    # ---------------------------------------------------------------- analysis
    @app.get("/api/assets")
    def assets():
        return [a.to_dict() | {"path": None} for a in data_mod.list_assets(data_dir)]

    @app.get("/api/chart")
    def chart(asset: str, tf: str | None = None, bars: int = Query(600, ge=50, le=MAX_BARS)):
        a, df = frame(asset, tf)
        tf = tf or a.base_timeframe
        x = compute_indicators(df, a.kind, tf)
        pos = composite(x)
        x = x.iloc[-bars:]
        pos = pos.iloc[-bars:]
        t = [int(ts.timestamp()) for ts in x.index]
        candles = [{"time": ti, "open": o, "high": h, "low": l, "close": c}
                   for ti, o, h, l, c in zip(t, x["open"], x["high"], x["low"], x["close"])]
        up = (x["close"] >= x["open"]).to_numpy()
        volume = [{"time": ti, "value": float(v), "color": "#26a69a88" if u else "#ef535088"}
                  for ti, v, u in zip(t, x["volume"], up)]
        hist = [{"time": ti, "value": float(v), "color": "#26a69a" if v >= 0 else "#ef5350"}
                for ti, v in zip(t, x["macd_hist"]) if not np.isnan(v)]
        d = pos.diff().fillna(0)
        markers = []
        for ti, dv, c in zip(t, d.to_numpy(), x["close"]):
            if dv > 0:
                markers.append({"time": ti, "position": "belowBar", "color": "#26a69a", "shape": "arrowUp", "text": "买"})
            elif dv < 0:
                markers.append({"time": ti, "position": "aboveBar", "color": "#ef5350", "shape": "arrowDown", "text": "卖"})
        spikes = [ti for ti, s in zip(t, x["vol_spike"]) if s]
        return _clean({
            "asset": a.to_dict() | {"path": None}, "timeframe": tf, "candles": candles, "volume": volume,
            "overlays": {k: _series(t, x[k]) for k in ("sma20", "sma50", "sma200", "ema12", "ema26",
                                                        "bb_upper", "bb_mid", "bb_lower", "vwap")},
            "obv": _series(t, x["obv"]), "vol_ma": _series(t, x["vol_ma"]), "rsi": _series(t, x["rsi"]),
            "macd": {"macd": _series(t, x["macd"]), "signal": _series(t, x["macd_signal"]), "hist": hist},
            "fibonacci": fibonacci_levels(df["high"], df["low"], lookback=min(120, len(df))),
            "support_resistance": support_resistance(df["high"], df["low"], df["close"]),
            "markers": markers, "volume_spikes": spikes,
            "marker_strategy": "综合评分策略 (composite) 的进出场点",
        })

    @app.get("/api/summary")
    def summary(asset: str, tf: str | None = None):
        a, df = frame(asset, tf)
        base = data_mod.load_asset(asset, None, data_dir)
        mtf = mtf_analysis(base, a.kind, a.base_timeframe)
        s = consolidated_summary(df, a.kind, tf or a.base_timeframe, mtf)
        return _clean(s | {"asset": a.id, "synthetic": a.synthetic, "source": a.source})

    @app.get("/api/mtf")
    def mtf(asset: str):
        a, base = frame(asset, None)
        return _clean(mtf_analysis(base, a.kind, a.base_timeframe) | {"asset": a.id})

    @app.get("/api/correlation")
    def correlation(kind: str = "all", tf: str = "1d", include_synthetic: bool = True):
        closes = {}
        for a in data_mod.list_assets(data_dir):
            if kind != "all" and a.kind != kind:
                continue
            if not include_synthetic and a.synthetic:
                continue
            if tf not in a.timeframes:
                continue
            s = data_mod.load_asset(a.id, tf, data_dir)["close"]
            s.index = s.index.normalize() if tf in ("1d", "1w", "1M") else s.index
            closes[a.id] = s
        if len(closes) < 2:
            return {"assets": list(closes), "matrix": [], "note": "需要至少 2 个资产"}
        m = correlation_matrix(closes)
        return _clean({"assets": list(m.columns), "matrix": m.to_numpy().tolist(), "timeframe": tf,
                       "note": "基于收益率的皮尔逊相关系数；合成数据与真实数据之间的相关性没有意义"})

    @app.get("/api/strategies")
    def strategies():
        return [{"id": k, "name": v[0]} for k, v in STRATEGIES.items()]

    @lru_cache(maxsize=32)
    def _grid(assets: tuple, tfs: tuple, strats: tuple, fee: float, stamp: float):
        return to_jsonable(run_grid(list(assets) or None, list(tfs) or None, list(strats) or None, fee))

    @app.get("/api/backtest")
    def backtest(assets: str = "", timeframes: str = "", strategies: str = "", fee_bps: float = 10.0):
        al = tuple(x for x in assets.split(",") if x)
        tl = tuple(x for x in timeframes.split(",") if x)
        sl = tuple(x for x in strategies.split(",") if x)
        bad = [s for s in sl if s not in STRATEGIES]
        if bad:
            raise HTTPException(400, f"unknown strategy {bad}")
        stamp = max((p.stat().st_mtime for p in data_dir.rglob("*.csv")), default=0)
        if data_dir != data_mod.DATA_DIR:
            rows = []  # tests with a custom root: run directly against that folder
            for a in data_mod.list_assets(data_dir):
                if al and a.id not in al:
                    continue
                from analysis.engine import run_strategy
                for tf in (tl or a.timeframes):
                    if tf not in a.timeframes:
                        continue
                    df = data_mod.load_asset(a.id, tf, data_dir)
                    if len(df) < 60:
                        continue
                    for s in (sl or STRATEGIES):
                        m = run_strategy(df, s, a.kind, tf, fee_bps); m.pop("equity")
                        rows.append({"asset": a.id, "kind": a.kind, "synthetic": a.synthetic, "timeframe": tf, **m})
            return to_jsonable(pd.DataFrame(rows))
        return _grid(al, tl, sl, fee_bps, stamp)

    @app.get("/api/signals")
    def signals():
        p = signals_payload()
        if not p:
            raise HTTPException(404, "output/signals.json not found; run python -m daily.run or python -m analysis.run")
        return JSONResponse(p)

    @app.post("/api/crypto/refresh")
    def crypto_refresh(exchange: str = Body("binance"), symbol: str = Body("BTC/USDT"),
                       timeframe: str = Body("1h"), limit: int = Body(1000)):
        _, status = data_mod.fetch_crypto(exchange, symbol, timeframe, limit=limit, cache_dir=data_dir / "crypto")
        data_mod._cached_load.cache_clear()
        return status

    # ---------------------------------------------------------------- execution
    @app.get("/api/exec/status")
    def exec_status():
        eng = engine()
        ctxs = eng.contexts(signals_payload())
        eq, pv = eng.equity(ctxs)
        positions = []
        for p in eng.state.positions():
            mark = float((ctxs.get(p["asset"]) or {}).get("close") or p["last_mark"] or p["entry_mid"])
            positions.append(p | {"mark": mark, "unrealized_gross": (mark - p["entry_mid"]) * p["qty"],
                                  "unrealized_net": p["qty"] * mark - p["entry_cash"] - (p["funding_paid"] or 0)})
        trades = eng.state.rows("SELECT net, gross FROM trades")
        costs = eng.state.rows("SELECT kind, SUM(amount) AS amt FROM costs GROUP BY kind")
        return _clean({
            "mode": eng.mode, "broker": eng.broker.describe(), "cash": eng.state.cash, "equity": eq,
            "positions_value": pv, "initial_cash": eng.state.get("initial_cash"), "positions": positions,
            "risk": eng.risk.status(eq), "closed_trades": len(trades),
            "realized_net": sum(t["net"] for t in trades), "realized_gross": sum(t["gross"] for t in trades),
            "costs": {c["kind"]: c["amt"] for c in costs}, "notify_channels": eng.notifier.channels,
            "signals_generated_at": signals_payload().get("generated_at"),
        })

    @app.post("/api/exec/mode")
    def exec_mode(mode: str = Body(..., embed=True)):
        from execution.engine import MODES
        if mode not in MODES:
            raise HTTPException(400, f"mode must be one of {MODES}")
        eng = engine()
        eng.state.set("mode", mode)
        eng.log.write("mode_changed", mode=mode, by="dashboard")
        return {"ok": True, "mode": mode}

    @app.get("/api/exec/pending")
    def exec_pending():
        out = []
        for o in engine().pending_orders():
            m = o.pop("meta")
            out.append(o | {"stop": m.get("stop"), "take_profit": m.get("take_profit"), "score": m.get("score"),
                            "est_cost": m.get("est_cost"), "sizing": m.get("sizing")})
        return _clean(out)

    @app.post("/api/exec/orders/{order_id}/confirm")
    def exec_confirm(order_id: int):
        return _clean(engine().confirm(order_id, signals_payload()))

    @app.post("/api/exec/orders/{order_id}/reject")
    def exec_reject(order_id: int):
        return _clean(engine().reject(order_id, by="dashboard"))

    @app.post("/api/exec/run_once")
    def exec_run_once():
        eng = engine()
        if eng.mode == "auto" and eng.broker.name != "paper":
            raise HTTPException(400, "dashboard won't run AUTO on a non-paper broker; use python -m execution.autotrader")
        payload = signals_payload()
        if not payload.get("assets"):
            raise HTTPException(400, "signals.json has no multi-asset section; run python -m daily.run first")
        rep = eng.run_once(payload)
        return _clean({k: rep[k] for k in ("mode", "fills", "rejections", "pending", "halts", "equity")} |
                      {"suggestions": rep.get("suggestions", [])})

    @app.post("/api/exec/manual_trade")
    def exec_manual(asset: str = Body(...), side: str = Body(...), qty: float = Body(...), price: float = Body(...),
                    note: str = Body("")):
        if side not in ("buy", "sell") or qty <= 0 or price <= 0:
            raise HTTPException(400, "side must be buy/sell and qty/price > 0")
        eng = engine()
        ctx = (signals_payload().get("assets") or {}).get(asset, {})
        return _clean(eng.manual_trade(asset, side, qty, price, ctx, note))

    @app.post("/api/exec/kill")
    def exec_kill(on: bool = Body(..., embed=True)):
        eng = engine()
        path = eng.risk.kill_switch_path
        if on:
            path.write_text("kill switch on\n")
        else:
            path.unlink(missing_ok=True)
        eng.state.set("kill_switch", on)
        eng.log.write("kill_switch", state="on" if on else "off", by="dashboard")
        return {"ok": True, "kill_switch": on}

    @app.post("/api/exec/reset_breaker")
    def exec_reset():
        eng = engine()
        n = eng.state.reset_halts("drawdown")
        eng.log.write("breaker_reset", count=n, by="dashboard")
        return {"ok": True, "reset": n}

    @app.get("/api/exec/log")
    def exec_log(limit: int = Query(200, ge=1, le=2000)):
        from execution.logger import DecisionLog
        from execution.runtime import load_config
        cfg = load_config(root / "config" / "execution.yaml")
        return list(reversed(DecisionLog(root / cfg.get("decision_log", "logs/decisions.jsonl")).tail(limit)))

    @app.get("/api/exec/trades")
    def exec_trades():
        st = engine().state
        return _clean({"trades": st.rows("SELECT * FROM trades ORDER BY id DESC LIMIT 200"),
                       "fills": st.rows("SELECT * FROM fills ORDER BY id DESC LIMIT 200"),
                       "equity": st.rows("SELECT ts, equity FROM equity ORDER BY id")})

    @app.get("/api/reports/daily")
    def daily_report():
        p = root / "reports" / "daily_summary.md"
        if not p.exists():
            raise HTTPException(404, "no daily summary yet")
        return {"markdown": p.read_text(encoding="utf-8")}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()


def main(argv: list[str] | None = None) -> int:
    import uvicorn
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    a = p.parse_args(argv)
    print(f"Dashboard: http://localhost:{a.port}")
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
