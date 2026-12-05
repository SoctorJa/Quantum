"""Dashboard API via FastAPI TestClient on an isolated root."""

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from analysis.sample_data import write_universe
from tests.conftest import REPO, ctx, payload


@pytest.fixture
def client(tmp_root):
    write_universe(tmp_root / "data", seed=3)
    cfg = (tmp_root / "config" / "execution.yaml").read_text(encoding="utf-8")
    (tmp_root / "config" / "execution.yaml").write_text(cfg.replace("use_live_order_book: true", "use_live_order_book: false"))
    (tmp_root / "output" / "signals.json").write_text(json.dumps(
        payload(ctx(asset="SYN-BTC-USDT", action="BUY", synthetic=True), ctx(asset="SYN-ETH-USDT", action="BUY", synthetic=True)) |
        {"latest": {"action": "HOLD"}, "signals": []}))
    from dashboard.app import create_app
    return TestClient(create_app(root=tmp_root, live_data=False))


def test_analysis_endpoints(client):
    assert client.get("/api/health").json()["ok"]
    assets = client.get("/api/assets").json()
    ids = {a["id"] for a in assets}
    assert {"SYN-SPY", "SYN-BTC-USDT"} <= ids and all(a["synthetic"] for a in assets)
    ch = client.get("/api/chart", params={"asset": "SYN-BTC-USDT", "tf": "4h", "bars": 200}).json()
    assert len(ch["candles"]) == 200 and ch["rsi"] and ch["macd"]["hist"] and ch["fibonacci"]["levels"]
    assert {"sma20", "bb_upper", "vwap"} <= set(ch["overlays"])
    s = client.get("/api/summary", params={"asset": "SYN-SPY", "tf": "1w"}).json()
    assert -100 <= s["score"] <= 100 and s["synthetic"] is True and s["mtf"]["timeframes"]
    assert client.get("/api/mtf", params={"asset": "SYN-ETH-USDT"}).json()["timeframes"][0]["timeframe"] == "1h"
    c = client.get("/api/correlation", params={"kind": "stock", "tf": "1d"}).json()
    assert len(c["matrix"]) == 5 and abs(c["matrix"][0][0] - 1) < 1e-9
    bt = client.get("/api/backtest", params={"assets": "SYN-SPY", "timeframes": "1d", "strategies": "sma_cross,macd"}).json()
    assert len(bt) == 2 and {"sharpe", "profit_factor", "max_drawdown", "exposure"} <= set(bt[0])
    assert client.get("/api/chart", params={"asset": "NOPE"}).status_code == 404
    assert client.get("/api/chart", params={"asset": "SYN-SPY", "tf": "4h"}).status_code == 400
    assert client.get("/api/signals").json()["assets"]
    assert client.get("/").status_code == 200


def test_execution_endpoints_semi_auto_flow(client):
    assert client.post("/api/exec/mode", json={"mode": "bogus"}).status_code == 400
    assert client.post("/api/exec/mode", json={"mode": "semi_auto"}).json()["mode"] == "semi_auto"
    # synthetic assets are not traded unless trade_synthetic: true
    r = client.post("/api/exec/run_once").json()
    assert r["pending"] == []
    log = client.get("/api/exec/log").json()
    assert any(e["event"] == "signal_skipped" for e in log)
    st = client.get("/api/exec/status").json()
    assert st["mode"] == "semi_auto" and st["equity"] == pytest.approx(100_000) and st["broker"]["is_live"] is False
    m = client.post("/api/exec/manual_trade", json={"asset": "SYN-BTC-USDT", "side": "buy", "qty": 1, "price": 100}).json()
    assert m["ok"]
    assert client.get("/api/exec/status").json()["positions"][0]["asset"] == "SYN-BTC-USDT"
    assert client.post("/api/exec/kill", json={"on": True}).json()["kill_switch"] is True
    assert client.get("/api/exec/status").json()["risk"]["kill_switch"] is True
    client.post("/api/exec/kill", json={"on": False})
    assert client.post("/api/exec/reset_breaker").json()["ok"]
    assert client.get("/api/exec/trades").json()["fills"]


def test_semi_auto_pending_confirm_via_api(client, tmp_root):
    cfg = (tmp_root / "config" / "execution.yaml").read_text(encoding="utf-8")
    (tmp_root / "config" / "execution.yaml").write_text(cfg.replace("trade_synthetic: false", "trade_synthetic: true"))
    client.post("/api/exec/mode", json={"mode": "semi_auto"})
    r = client.post("/api/exec/run_once").json()
    assert len(r["pending"]) == 2
    pend = client.get("/api/exec/pending").json()
    ok = client.post(f"/api/exec/orders/{pend[0]['id']}/confirm").json()
    assert ok["ok"]
    client.post(f"/api/exec/orders/{pend[1]['id']}/reject")
    assert client.get("/api/exec/pending").json() == []
    assert len(client.get("/api/exec/status").json()["positions"]) == 1
