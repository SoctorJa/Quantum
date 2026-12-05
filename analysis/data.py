"""Unified market-data layer for stocks (CSV) and crypto (CCXT or CSV).

Folder layout
-------------
data/stocks/<ID>.csv          daily bars, e.g. AAPL.csv (Yahoo export) or SYN-AAPL.csv
data/crypto/<ID>_<tf>.csv     crypto bars at a base timeframe, e.g. SYN-BTC-USDT_1h.csv
                              or BINANCE-BTC-USDT_1h.csv (CCXT cache, written by fetch_crypto)

Every CSV needs at least `date` and `close`; `open/high/low/volume` are
optional (see data/CSV_FORMAT.md). Lines starting with `#` are comments; a
comment containing "SYNTHETIC: true" or "SYNTHETIC DATA" marks the file as
synthetic so the API and UI can label it.

All timestamps are treated as UTC (naive datetimes in UTC).
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from analysis.io import ALIASES

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
STOCK_DIR = DATA_DIR / "stocks"
CRYPTO_DIR = DATA_DIR / "crypto"

# Timeframes each asset class can be viewed at (base timeframe first).
STOCK_TIMEFRAMES = ["1d", "1w", "1M"]
CRYPTO_TIMEFRAMES = ["1h", "4h", "1d", "1w"]
TF_ORDER = ["1m", "5m", "15m", "1h", "4h", "1d", "1w", "1M"]


@dataclass
class Asset:
    id: str
    name: str
    kind: str  # "stock" | "crypto"
    base_timeframe: str
    timeframes: list[str]
    synthetic: bool
    source: str
    path: str
    meta: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["path"] = str(Path(self.path).relative_to(ROOT)) if str(self.path).startswith(str(ROOT)) else self.path
        return d


# ---------------------------------------------------------------------------
# CSV reading
# ---------------------------------------------------------------------------

def read_header(path: Path) -> dict[str, str]:
    """Parse leading `# KEY: value` comment lines into a dict (keys upper-case).
    Free-text comments are kept under NOTE."""
    meta: dict[str, str] = {}
    notes = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.startswith("#"):
                break
            text = line[1:].strip()
            if ":" in text and text.split(":", 1)[0].strip().replace("_", "").isalnum() and text.split(":", 1)[0].strip().isupper():
                k, v = text.split(":", 1)
                meta[k.strip().upper()] = v.strip()
            else:
                notes.append(text)
    if notes:
        meta["NOTE"] = " ".join(notes)
    return meta


def is_synthetic(meta: dict[str, str]) -> bool:
    if meta.get("SYNTHETIC", "").lower() in ("true", "yes", "1"):
        return True
    return "SYNTHETIC DATA" in meta.get("NOTE", "").upper()


def load_ohlcv(path: str | Path) -> pd.DataFrame:
    """Load a CSV into a DataFrame indexed by UTC-naive DatetimeIndex with
    float columns open, high, low, close, volume (sorted, de-duplicated)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"price CSV not found: {path}")
    raw = pd.read_csv(path, comment="#", skipinitialspace=True)
    raw = raw.rename(columns={c: ALIASES[str(c).strip().lower()] for c in raw.columns if str(c).strip().lower() in ALIASES})
    if "date" not in raw.columns or "close" not in raw.columns:
        raise ValueError(f"{path} needs at least 'date' and 'close' columns")
    for col in ("open", "high", "low"):
        if col not in raw.columns:
            raw[col] = raw["close"]
    if "volume" not in raw.columns:
        raw["volume"] = 0.0

    dates = raw["date"]
    if pd.api.types.is_numeric_dtype(dates):
        # epoch seconds or milliseconds
        unit = "ms" if float(dates.iloc[0]) > 1e11 else "s"
        idx = pd.to_datetime(dates, unit=unit, utc=True)
    else:
        idx = pd.to_datetime(dates, utc=True, errors="coerce", format="mixed")
    if idx.isna().any():
        raise ValueError(f"{path} has {int(idx.isna().sum())} unparseable date(s)")
    frame = raw[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
    frame.index = pd.DatetimeIndex(idx).tz_convert(None)
    frame.index.name = "date"
    frame = frame.dropna(subset=["close"])
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    return frame.astype(float)


@lru_cache(maxsize=64)
def _cached_load(path: str, mtime: float) -> pd.DataFrame:
    return load_ohlcv(path)


def load_cached(path: str | Path) -> pd.DataFrame:
    """load_ohlcv with an in-memory cache keyed on file mtime."""
    p = Path(path)
    return _cached_load(str(p), p.stat().st_mtime).copy()


# ---------------------------------------------------------------------------
# Asset registry
# ---------------------------------------------------------------------------

def _crypto_display(asset_id: str, meta: dict[str, str]) -> str:
    symbol = meta.get("SYMBOL")
    if not symbol:
        parts = asset_id.split("-")
        symbol = "/".join(parts[-2:]) if len(parts) >= 2 else asset_id
    exch = meta.get("EXCHANGE")
    return f"{symbol} · {exch}" if exch else symbol


def list_assets(data_dir: Path | None = None) -> list[Asset]:
    """Scan data/stocks and data/crypto and return the available assets."""
    base = Path(data_dir) if data_dir else DATA_DIR
    assets: list[Asset] = []

    for path in sorted((base / "stocks").glob("*.csv")):
        meta = read_header(path)
        syn = is_synthetic(meta)
        assets.append(
            Asset(
                id=path.stem,
                name=meta.get("NAME", path.stem),
                kind="stock",
                base_timeframe="1d",
                timeframes=list(STOCK_TIMEFRAMES),
                synthetic=syn,
                source=meta.get("SOURCE", "synthetic" if syn else "csv"),
                path=str(path),
                meta=meta,
            )
        )

    for path in sorted((base / "crypto").glob("*.csv")):
        stem = path.stem
        if "_" in stem:
            asset_id, tf = stem.rsplit("_", 1)
        else:
            asset_id, tf = stem, "1h"
        if tf not in TF_ORDER:
            asset_id, tf = stem, "1h"
        meta = read_header(path)
        syn = is_synthetic(meta)
        tfs = [t for t in CRYPTO_TIMEFRAMES if TF_ORDER.index(t) >= TF_ORDER.index(tf)]
        if tf not in tfs:
            tfs.insert(0, tf)
        assets.append(
            Asset(
                id=asset_id,
                name=_crypto_display(asset_id, meta),
                kind="crypto",
                base_timeframe=tf,
                timeframes=tfs,
                synthetic=syn,
                source=meta.get("SOURCE", "synthetic" if syn else "csv"),
                path=str(path),
                meta=meta,
            )
        )
    return assets


def get_asset(asset_id: str, data_dir: Path | None = None) -> Asset:
    for a in list_assets(data_dir):
        if a.id == asset_id:
            return a
    raise KeyError(f"unknown asset: {asset_id}")


def load_asset(asset_id: str, timeframe: str | None = None, data_dir: Path | None = None) -> pd.DataFrame:
    """Load an asset and resample to `timeframe` (default: its base)."""
    from analysis.mtf import resample_ohlcv

    asset = get_asset(asset_id, data_dir)
    df = load_cached(asset.path)
    tf = timeframe or asset.base_timeframe
    if tf not in asset.timeframes:
        raise ValueError(f"{asset_id} supports timeframes {asset.timeframes}, not {tf}")
    if tf == asset.base_timeframe:
        return df
    return resample_ohlcv(df, tf, kind=asset.kind)


# ---------------------------------------------------------------------------
# Crypto via CCXT public endpoints (no API key)
# ---------------------------------------------------------------------------

def crypto_asset_id(exchange: str, symbol: str) -> str:
    return f"{exchange.upper()}-{symbol.replace('/', '-').replace(':', '-').upper()}"


def write_ohlcv_csv(df: pd.DataFrame, path: Path, meta: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        for k, v in meta.items():
            fh.write(f"# {k}: {v}\n")
        out = df.copy()
        out.index = out.index.strftime("%Y-%m-%d %H:%M:%S")
        out.index.name = "date"
        out.to_csv(fh)
    tmp.replace(path)  # atomic: never leave a half-written cache
    return path


def fetch_crypto(
    exchange: str = "binance",
    symbol: str = "BTC/USDT",
    timeframe: str = "1h",
    limit: int = 1000,
    cache_dir: Path | None = None,
    timeout_ms: int = 15000,
    retries: int = 2,
    exchange_obj: Any = None,
) -> tuple[pd.DataFrame | None, dict[str, Any]]:
    """Fetch public OHLCV via CCXT and cache it to data/crypto/<ID>_<tf>.csv.

    Never raises for network/exchange errors: returns (df_or_cached_or_None,
    status). status["ok"] tells whether a *live* fetch succeeded;
    status["from_cache"] tells whether the returned frame came from disk.
    `exchange_obj` lets tests inject a fake exchange.
    """
    cache_dir = Path(cache_dir) if cache_dir else CRYPTO_DIR
    asset_id = crypto_asset_id(exchange, symbol)
    path = cache_dir / f"{asset_id}_{timeframe}.csv"
    status: dict[str, Any] = {
        "ok": False,
        "from_cache": False,
        "exchange": exchange,
        "symbol": symbol,
        "timeframe": timeframe,
        "asset_id": asset_id,
        "path": str(path),
        "error": None,
        "rows": 0,
    }

    try:
        if exchange_obj is None:
            import ccxt  # imported lazily so the rest works without ccxt

            if not hasattr(ccxt, exchange):
                raise ValueError(f"ccxt has no exchange '{exchange}'")
            exchange_obj = getattr(ccxt, exchange)({"timeout": timeout_ms, "enableRateLimit": True})
        last_err: Exception | None = None
        rows = None
        for attempt in range(retries + 1):
            try:
                rows = exchange_obj.fetch_ohlcv(symbol, timeframe, limit=limit)
                break
            except Exception as err:  # network / exchange errors
                last_err = err
                if attempt < retries:
                    time.sleep(1.0 * (attempt + 1))
        if rows is None:
            raise last_err or RuntimeError("fetch failed")
        if not rows:
            raise RuntimeError("exchange returned no candles")
        # Some exchanges cap candles per request (e.g. OKX 300): page backwards with `since`.
        if len(rows) < limit and hasattr(exchange_obj, "parse_timeframe"):
            tf_ms = int(exchange_obj.parse_timeframe(timeframe) * 1000)
            chunk = len(rows)
            for _ in range(10):
                if len(rows) >= limit:
                    break
                since = int(rows[0][0]) - chunk * tf_ms
                try:
                    older = exchange_obj.fetch_ohlcv(symbol, timeframe, since=since, limit=chunk)
                except Exception:
                    break
                older = [r for r in older if r[0] < rows[0][0]]
                if not older:
                    break
                rows = older + rows
            rows = rows[-limit:]
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
        df.index = pd.to_datetime(df.pop("ts"), unit="ms", utc=True).dt.tz_convert(None)
        df.index.name = "date"
        df = df[~df.index.duplicated(keep="last")].sort_index().astype(float)
        meta = {
            "SOURCE": f"ccxt:{exchange}",
            "EXCHANGE": exchange,
            "SYMBOL": symbol,
            "TIMEFRAME": timeframe,
            "SYNTHETIC": "false",
            "FETCHED_AT": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "NOTE_TZ": "timestamps are UTC bar open times; last bar may still be forming",
        }
        write_ohlcv_csv(df, path, meta)
        status.update(ok=True, rows=len(df), last_bar=str(df.index[-1]))
        return df, status
    except Exception as err:
        status["error"] = f"{type(err).__name__}: {str(err)[:300]}"
        if path.exists():
            try:
                df = load_ohlcv(path)
                status.update(from_cache=True, rows=len(df), last_bar=str(df.index[-1]))
                return df, status
            except Exception as cache_err:  # corrupt cache
                status["error"] += f" | cache unreadable: {cache_err}"
        return None, status


def main(argv: list[str] | None = None) -> int:
    """CLI: python -m analysis.data fetch binance BTC/USDT 1h [limit]"""
    import argparse
    import json

    p = argparse.ArgumentParser(description="Market data utilities")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="fetch public crypto OHLCV via CCXT and cache it")
    f.add_argument("exchange")
    f.add_argument("symbol")
    f.add_argument("timeframe", nargs="?", default="1h")
    f.add_argument("--limit", type=int, default=1000)
    sub.add_parser("list", help="list available assets")
    args = p.parse_args(argv)
    if args.cmd == "list":
        for a in list_assets():
            print(f"{a.id:24s} {a.kind:6s} {a.base_timeframe:3s} synthetic={a.synthetic} source={a.source}")
        return 0
    _, status = fetch_crypto(args.exchange, args.symbol, args.timeframe, limit=args.limit)
    print(json.dumps(status, indent=2, ensure_ascii=False))
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
