"""Shared fetch → analyse → write signals.json → paper decision cycle.

Used by the 15-minute autotrader loop and by `python -m daily.run`. Both
share the same SQLite state, so signal-bar dedupe in the execution engine
stops them from trading the same candle twice.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from analysis.data import fetch_crypto, get_asset, load_asset
from analysis.feed import asset_entry, build_feed
from analysis.mtf import resample_ohlcv
from execution.logger import now_iso
from execution.runtime import ROOT

GatherFn = Callable[[dict, bool], tuple[dict, dict, dict]]


def gather(cfg: dict, fetch: bool = True) -> tuple[dict, dict, dict]:
    """Return (asset feed entries, data source info, signal-timeframe frames)."""
    entries, sources, frames = {}, {}, {}
    for item in cfg.get("universe", []):
        aid, kind = item["asset"], item["kind"]
        meta = dict(item)
        info = {"kind": kind}
        df = None
        try:
            if kind == "crypto" and item.get("exchange"):
                if fetch:
                    df, status = fetch_crypto(item["exchange"], item["symbol"], item.get("base_tf", "1h"), limit=1000)
                else:
                    df, status = None, {"ok": False, "from_cache": False, "error": "fetch disabled"}
                    try:
                        df = load_asset(aid, item.get("base_tf", "1h"))
                        status["from_cache"] = True
                    except Exception:
                        df = None
                if df is not None:
                    info.update(
                        source=f"ccxt:{item['exchange']} {item['symbol']}",
                        synthetic=False,
                        data_status="live" if status.get("ok") else "cached",
                        note="" if status.get("ok") else f"实时抓取失败，使用缓存：{status.get('error', '')[:80]}",
                    )
                elif item.get("fallback"):
                    fb = get_asset(item["fallback"])
                    df = load_asset(fb.id, fb.base_timeframe)
                    info.update(
                        source=f"synthetic ({fb.id})",
                        synthetic=True,
                        data_status="synthetic_fallback",
                        note=f"实时和缓存都不可用：{(status.get('error') or '')[:80]}",
                    )
                else:
                    raise RuntimeError(status.get("error") or "no data")
            else:
                a = get_asset(aid)
                df = load_asset(aid, a.base_timeframe)
                meta["base_tf"] = a.base_timeframe
                info.update(
                    source=a.source,
                    synthetic=a.synthetic,
                    data_status="synthetic" if a.synthetic else "csv",
                    note=a.meta.get("NAME", ""),
                )
            base_tf = meta.get("base_tf", "1h" if kind == "crypto" else "1d")
            sig_tf = meta.get("signal_tf", base_tf)
            df_sig = df if sig_tf == base_tf else resample_ohlcv(df, sig_tf, kind=kind)
            meta.update(
                synthetic=info["synthetic"],
                source=info["source"],
                data_status=info["data_status"],
                base_tf=base_tf,
            )
            entries[aid] = asset_entry(aid, df, df_sig, meta)
            frames[aid] = df_sig
            info.update(last_bar=str(df.index[-1]), bars=len(df))
        except Exception as err:
            info.update(
                data_status="error",
                note=f"{type(err).__name__}: {str(err)[:120]}",
                synthetic=None,
                source="—",
            )
        sources[aid] = info
    return entries, sources, frames


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def compose_payload(
    cfg: dict[str, Any],
    fetch: bool = True,
    source_label: str = "cycle",
    gather_fn: GatherFn | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Fetch/load the configured universe and build a v2 signals payload."""
    entries, sources, frames = (gather_fn or gather)(cfg, fetch)
    if not entries:
        raise RuntimeError("no asset could be loaded")
    real = [k for k in entries if not entries[k].get("synthetic")]
    primary = real[0] if real else next(iter(entries))
    payload = build_feed(
        primary,
        frames[primary],
        entries,
        now_iso(),
        f"{source_label} multi-asset feed (primary {primary})",
        sources,
    )
    return payload, sources, frames


def write_feed(
    payload: dict[str, Any],
    cfg: dict[str, Any],
    root: Path | None = None,
    write_csv: bool = True,
) -> Path:
    root = Path(root) if root else ROOT
    path = root / cfg.get("signals_path", "output/signals.json")
    write_json_atomic(path, payload)
    if write_csv and payload.get("signals"):
        pd.DataFrame(payload["signals"]).to_csv(path.with_suffix(".csv"), index=False)
    return path


def refresh_and_trade(
    eng: Any,
    cfg: dict[str, Any],
    fetch: bool = True,
    source_label: str = "cycle",
    gather_fn: GatherFn | None = None,
    root: Path | None = None,
    write_csv: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Refresh market data, rewrite signals.json, then run one decision pass.

    Returns (payload, sources, report).
    """
    payload, sources, _frames = compose_payload(
        cfg, fetch=fetch, source_label=source_label, gather_fn=gather_fn
    )
    write_feed(payload, cfg, root=root, write_csv=write_csv)
    report = eng.run_once(payload)
    report["data_sources"] = sources
    return payload, sources, report


def cycle_summary(payload: dict[str, Any], sources: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    """Compact, JSON-serialisable snapshot for the loop log."""
    assets = {}
    for aid, ctx in (payload.get("assets") or {}).items():
        src = sources.get(aid) or {}
        assets[aid] = {
            "close": ctx.get("close"),
            "action": ctx.get("action"),
            "score": ctx.get("score"),
            "bar": ctx.get("date"),
            "source": src.get("source") or ctx.get("source"),
            "data_status": src.get("data_status"),
            "last_bar": src.get("last_bar"),
            "synthetic": bool(ctx.get("synthetic")),
        }
    return {
        "started_at": report.get("started_at"),
        "generated_at": payload.get("generated_at"),
        "equity": report.get("equity"),
        "fills": len(report.get("fills") or []),
        "rejections": len(report.get("rejections") or []),
        "pending": len(report.get("pending") or []),
        "deduped": len(report.get("deduped") or []),
        "assets": assets,
    }
