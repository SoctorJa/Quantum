"""Shared fixtures: an isolated project root in tmp_path (never touches the real
state/, logs/, reports/ or output/)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pandas as pd
import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def tmp_root(tmp_path: Path) -> Path:
    shutil.copytree(REPO / "config", tmp_path / "config")
    for d in ("state", "logs", "output", "reports", "data/stocks", "data/crypto"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    return tmp_path


def load_cfg(root: Path, **risk_overrides) -> dict:
    cfg = yaml.safe_load((root / "config" / "execution.yaml").read_text(encoding="utf-8"))
    cfg["risk"].update(risk_overrides)
    return cfg


def ctx(asset="TEST-USDT", close=100.0, action="BUY", score=60.0, atr_pct=0.02, kind="crypto",
        venue="binance", instrument="spot", synthetic=False, avg_volume=1e9, low=None, high=None, **kw):
    c = {"asset": asset, "kind": kind, "venue": venue, "instrument": instrument, "close": close,
         "high": high if high is not None else close, "low": low if low is not None else close,
         "atr": close * atr_pct, "atr_pct": atr_pct, "action": action, "score": score,
         "label": "BUY" if action == "BUY" else action, "label_zh": "看多", "avg_volume": avg_volume,
         "bars_per_day": 6, "synthetic": synthetic, "source": "test", "timeframe": "4h"}
    c.update(kw)
    return c


def payload(*ctxs) -> dict:
    return {"generated_at": "test", "assets": {c["asset"]: c for c in ctxs}}


def ohlcv(n=300, seed=0, freq="1D", start="2024-01-01", drift=0.0005) -> pd.DataFrame:
    import numpy as np
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=n, freq=freq)
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.01, n)))
    open_ = np.concatenate([[100], close[:-1]])
    high = np.maximum(open_, close) * 1.003
    low = np.minimum(open_, close) * 0.997
    vol = rng.uniform(1000, 2000, n)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": vol}, index=idx)
