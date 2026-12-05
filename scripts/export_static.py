#!/usr/bin/env python3
"""Export a read-only dashboard snapshot (HTML + JSON) for GitHub Pages.

    python scripts/export_static.py --out site --fetch
    python scripts/export_static.py --out site --no-fetch   # cached / synthetic only

Paper-only: this script never places orders, never reads .env API keys, and
never sets live trading flags. Market data comes from CCXT public endpoints
(or from CSVs already in data/).

Binance's public REST API is often blocked from US GitHub Actions runners;
exchanges are tried in the order OKX → Kraken → Bybit → Binance.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.data import CRYPTO_DIR, fetch_crypto, load_ohlcv, write_ohlcv_csv
from analysis.engine import run_grid, to_jsonable
from analysis.strategies import STRATEGIES

# Prefer venues that usually work from cloud CI (Binance often geo-blocks AWS).
FETCH_ORDER = ("okx", "kraken", "bybit", "binance")
USD_VENUES = {"kraken", "coinbase"}

STATIC_SRC = ROOT / "scripts" / "static_site"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _symbol_for(exchange: str, symbol: str) -> str:
    if exchange in USD_VENUES and symbol.endswith("/USDT"):
        return symbol.replace("/USDT", "/USD")
    return symbol


def fetch_with_fallback(wanted_id: str, preferred_exchange: str, symbol: str,
                        timeframe: str = "1h", limit: int = 1000,
                        cache_dir: Path | None = None) -> dict:
    """Fetch public OHLCV and store it under wanted_id (stable snapshot name)."""
    dest_dir = Path(cache_dir) if cache_dir else CRYPTO_DIR
    dest = dest_dir / f"{wanted_id}_{timeframe}.csv"
    tried, last = [], None
    exchanges = [preferred_exchange] + [e for e in FETCH_ORDER if e != preferred_exchange]
    # Stage CCXT downloads in a temp dir so fallback venues do not create
    # extra assets (e.g. OKX-BTC-USDT) next to the stable wanted_id file.
    with tempfile.TemporaryDirectory(prefix="ccxt-export-") as td:
        staging = Path(td)
        for ex in exchanges:
            sym = _symbol_for(ex, symbol)
            tried.append(f"{ex}:{sym}")
            df, status = fetch_crypto(ex, sym, timeframe, limit=limit, cache_dir=staging)
            last = status
            if status.get("ok") and df is not None and len(df):
                meta = {
                    "SOURCE": f"ccxt:{ex}",
                    "EXCHANGE": ex,
                    "SYMBOL": sym,
                    "TIMEFRAME": timeframe,
                    "SYNTHETIC": "false",
                    "FETCHED_AT": _now(),
                    "WANTED_ID": wanted_id,
                    "NOTE": (
                        f"public OHLCV; fetched via {ex} {sym}"
                        + (f" (fallback from {preferred_exchange})" if ex != preferred_exchange else "")
                    ),
                }
                write_ohlcv_csv(df, dest, meta)
                return {
                    "ok": True, "asset_id": wanted_id, "exchange": ex, "symbol": sym,
                    "rows": len(df), "last_bar": str(df.index[-1]), "path": str(dest),
                    "fallback": ex != preferred_exchange, "tried": tried,
                }
    # Keep whatever file already exists so the snapshot can still be built.
    cached = dest.exists()
    return {
        "ok": False, "asset_id": wanted_id, "cached": cached,
        "error": (last or {}).get("error"), "tried": tried, "path": str(dest),
    }


def refresh_universe(cfg: dict, fetch: bool) -> list[dict]:
    reports = []
    if not fetch:
        return reports
    for item in cfg.get("universe", []):
        if item.get("kind") != "crypto" or not item.get("symbol"):
            continue
        reports.append(fetch_with_fallback(
            item["asset"], item.get("exchange") or "okx", item["symbol"],
            item.get("base_tf", "1h"),
        ))
    return reports


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")


def export(out: Path, fetch: bool, root: Path = ROOT) -> dict:
    from execution.costs import load_yaml
    from fastapi.testclient import TestClient
    from dashboard.app import create_app

    cfg = load_yaml(root / "config" / "execution.yaml")
    fetch_report = refresh_universe(cfg, fetch=fetch)

    # Re-import after files on disk changed so list_assets sees new headers.
    import analysis.data as data_mod
    data_mod._cached_load.cache_clear()

    client = TestClient(create_app(root=root, live_data=False))
    assets = client.get("/api/assets").json()
    if not assets:
        raise RuntimeError("no assets found under data/")

    data_dir = out / "data"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True)

    charts_index: dict[str, list[str]] = {}
    for a in assets:
        tfs = list(a.get("timeframes") or [a["base_timeframe"]])
        # Keep the snapshot small: default + a higher timeframe.
        if a["kind"] == "crypto":
            pick = [t for t in ("1h", "4h", "1d") if t in tfs]
        else:
            pick = [t for t in ("1d", "1w") if t in tfs]
        if not pick:
            pick = tfs[:1]
        charts_index[a["id"]] = pick
        aid = a["id"]
        for tf in pick:
            ch = client.get("/api/chart", params={"asset": aid, "tf": tf, "bars": 400})
            su = client.get("/api/summary", params={"asset": aid, "tf": tf})
            if ch.status_code == 200:
                write_json(data_dir / "chart" / f"{aid}__{tf}.json", ch.json())
            if su.status_code == 200:
                write_json(data_dir / "summary" / f"{aid}__{tf}.json", su.json())
        mtf = client.get("/api/mtf", params={"asset": aid})
        if mtf.status_code == 200:
            write_json(data_dir / "mtf" / f"{aid}.json", mtf.json())

    for kind in ("all", "stock", "crypto"):
        for tf in ("1h", "4h", "1d", "1w"):
            for syn in (True, False):
                r = client.get("/api/correlation", params={"kind": kind, "tf": tf, "include_synthetic": syn})
                if r.status_code == 200:
                    write_json(data_dir / "correlation" / f"{kind}__{tf}__syn{int(syn)}.json", r.json())

    write_json(data_dir / "strategies.json", client.get("/api/strategies").json())
    # Pre-compute the full grid once; the static page filters in the browser.
    grid = to_jsonable(run_grid(fee_bps=10.0))
    write_json(data_dir / "backtest.json", grid)
    write_json(data_dir / "assets.json", assets)

    sig = client.get("/api/signals")
    if sig.status_code == 200:
        write_json(data_dir / "signals.json", sig.json())

    notes = []
    for fr in fetch_report:
        if fr.get("ok") and fr.get("fallback"):
            notes.append(f"{fr['asset_id']} 改用 {fr['exchange']}（{fr['symbol']}）")
        elif not fr.get("ok"):
            notes.append(f"{fr.get('asset_id')} 实时抓取失败，使用缓存/合成")
    if not fetch:
        notes.append("未请求实时行情，使用仓库内缓存或合成 CSV")
    meta = {
        "generated_at": _now(),
        "paper_only": True,
        "live_trading": False,
        "note": "；".join(notes) or "公开行情快照",
        "fetch": fetch_report,
        "charts": charts_index,
        "disclaimer": "不是投资建议。静态站点只读，不执行任何订单。",
    }
    write_json(data_dir / "meta.json", meta)

    for name in ("index.html", "style.css", "app.js"):
        shutil.copy2(STATIC_SRC / name, out / name)
    return meta


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Export a static dashboard snapshot (paper-only, no keys).")
    p.add_argument("--out", default=str(ROOT / "site"), help="output directory (default: site/)")
    p.add_argument("--fetch", dest="fetch", action="store_true", default=True)
    p.add_argument("--no-fetch", dest="fetch", action="store_false")
    p.add_argument("--root", default=str(ROOT))
    a = p.parse_args(argv)
    out, root = Path(a.out).resolve(), Path(a.root).resolve()
    out.mkdir(parents=True, exist_ok=True)
    meta = export(out, fetch=a.fetch, root=root)
    print(json.dumps({"out": str(out), "generated_at": meta["generated_at"], "note": meta["note"],
                      "charts": meta["charts"], "fetch": meta["fetch"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
