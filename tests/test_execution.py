"""Execution: paper fills, gross/net reconciliation, risk rules, semi-auto flow,
notifications, secret redaction, CCXT safety."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from execution.brokers.ccxt_broker import CCXTBroker, LiveTradingNotConfirmed
from execution.runtime import build_engine
from tests.conftest import ctx, load_cfg, payload

SECRETS = {"BINANCE_API_KEY": "AKIAsupersecretkey123", "BINANCE_API_SECRET": "topsecretvalue456xyz",
           "TELEGRAM_BOT_TOKEN": "123456:ABCtelegramtokenXYZ", "TELEGRAM_CHAT_ID": "987654321",
           "NOTIFY_WEBHOOK_URL": "https://hooks.example.com/secretpath999"}


def make(tmp_root, mode="auto", env=None, http_post=None, **risk):
    cfg = load_cfg(tmp_root, **risk)
    cfg["simulation"]["use_live_order_book"] = False
    return build_engine(cfg, mode=mode, broker="paper", root=tmp_root, live_data=False,
                        env=env if env is not None else {}, http_post=http_post)


def test_paper_round_trip_gross_minus_costs_equals_net(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.2)
    r1 = eng.run_once(payload(ctx(close=100.0, action="BUY")))
    assert len(r1["fills"]) == 1 and eng.state.position("TEST-USDT")
    f = r1["fills"][0]
    assert f["fee"] > 0 and f["spread_cost"] > 0 and f["model"] == "sqrt_impact"
    r2 = eng.run_once(payload(ctx(close=110.0, action="SELL", score=-60)))
    t = r2["trades"][0]
    assert t["gross"] == pytest.approx((110 - 100) * t["qty"])
    assert t["gross"] - t["fees"] - t["spread"] - t["impact"] - t["funding"] == pytest.approx(t["net"])
    assert eng.state.cash - 100_000 == pytest.approx(t["net"])  # flat again: cash change == net P&L
    costs = sum(r["amt"] for r in eng.state.rows("SELECT SUM(amount) AS amt FROM costs"))
    assert costs == pytest.approx(t["fees"] + t["spread"] + t["impact"])


def test_funding_accrual_on_perp(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.2)
    eng.run_once(payload(ctx(close=100.0, action="BUY", instrument="perp")))
    p = eng.state.position("TEST-USDT")
    cash0 = eng.state.cash
    later = datetime.fromisoformat(p["last_funding_ts"]) + timedelta(hours=16)
    ev = eng.accrue_funding({"TEST-USDT": ctx(close=100.0)}, now=later)
    assert ev[0]["intervals"] == 2 and ev[0]["rate_source"] == "default"
    expected = p["qty"] * 100.0 * 0.0001 * 2
    assert cash0 - eng.state.cash == pytest.approx(expected)
    r = eng.run_once(payload(ctx(close=100.0, action="SELL", score=-60, instrument="perp")))
    t = r["trades"][0]
    assert t["funding"] == pytest.approx(expected)
    assert t["gross"] - t["fees"] - t["spread"] - t["impact"] - t["funding"] == pytest.approx(t["net"])


def test_atr_sizing_and_position_cap(tmp_root):
    eng = make(tmp_root)
    s = eng.risk.size(100_000, 100.0, atr=2.0)  # risk 1% / (2*ATR=4) = 250 units -> 25k notional (= cap)
    assert s["qty"] == pytest.approx(250.0) and s["stop"] == pytest.approx(96.0) and s["take_profit"] == pytest.approx(106.0)
    s2 = eng.risk.size(100_000, 100.0, atr=0.5)  # would be 1000 units -> capped at 25% = 250
    assert s2["qty"] == pytest.approx(250.0) and "上限" in s2["note"]
    s3 = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.1).risk.size(100_000, 50.0, None)
    assert s3["qty"] == pytest.approx(200.0)


def test_daily_loss_halt_blocks_new_entries(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.25, max_daily_loss_pct=0.03, max_drawdown_pct=0.9,
               stop_loss_pct=0.5)
    eng.run_once(payload(ctx(close=100.0, action="BUY")))
    r = eng.run_once(payload(ctx(close=80.0, action="HOLD"), ctx(asset="OTHER-USDT", close=10.0, action="BUY")))
    kinds = [h["kind"] for h in r["halts"]]
    assert "daily_loss" in kinds
    rej = [x for x in r["rejections"] if x["asset"] == "OTHER-USDT"]
    assert rej and any("日亏损" in m for m in rej[0]["reasons"])


def test_drawdown_breaker_until_manual_reset(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.25, max_daily_loss_pct=0.9, max_drawdown_pct=0.04,
               stop_loss_pct=0.5)
    eng.run_once(payload(ctx(close=100.0, action="BUY")))
    r = eng.run_once(payload(ctx(close=80.0, action="HOLD")))
    assert any(h["kind"] == "drawdown" for h in r["halts"])
    r2 = eng.run_once(payload(ctx(asset="OTHER-USDT", close=10.0, action="BUY")))
    assert any("熔断" in m for m in r2["rejections"][0]["reasons"])
    assert eng.state.reset_halts("drawdown") == 1
    r3 = eng.run_once(payload(ctx(asset="OTHER-USDT", close=10.0, action="BUY")))
    assert r3["fills"] and not r3["rejections"]


def test_edge_filter_rejects_when_cost_exceeds_edge(tmp_root):
    eng = make(tmp_root, min_edge_to_cost=1.5)
    r = eng.run_once(payload(ctx(close=100.0, action="BUY", score=16, atr_pct=0.0005, venue="kraken")))
    assert not r["fills"] and any("往返成本" in m for m in r["rejections"][0]["reasons"])


def test_max_orders_per_day_and_kill_switch(tmp_root):
    eng = make(tmp_root, max_orders_per_day=1, sizing="fixed_fraction", fixed_fraction=0.1)
    eng.run_once(payload(ctx(asset="A-USDT", action="BUY")))
    r = eng.run_once(payload(ctx(asset="B-USDT", action="BUY")))
    assert any("下单数" in m for m in r["rejections"][0]["reasons"])
    eng.risk.kill_switch_path.write_text("on")
    r2 = eng.run_once(payload(ctx(asset="A-USDT", action="SELL", score=-60)))
    assert not r2["fills"] and any("kill" in m for m in r2["rejections"][0]["reasons"])


def test_semi_auto_confirm_and_reject_flow(tmp_root):
    eng = make(tmp_root, mode="semi_auto", sizing="fixed_fraction", fixed_fraction=0.1)
    p = payload(ctx(asset="A-USDT", action="BUY"), ctx(asset="B-USDT", action="BUY"))
    r = eng.run_once(p)
    assert not r["fills"] and len(r["pending"]) == 2 and not eng.state.positions()
    eng.run_once(p)  # no duplicate pending orders
    pend = eng.pending_orders()
    assert len(pend) == 2
    res = eng.confirm(pend[0]["id"], p)
    assert res["ok"] and eng.state.position("A-USDT")
    eng.reject(pend[1]["id"])
    assert not eng.pending_orders() and not eng.state.position("B-USDT")
    statuses = {o["asset"]: o["status"] for o in eng.state.rows("SELECT asset, status FROM orders")}
    assert statuses == {"A-USDT": "filled", "B-USDT": "rejected"}


def test_manual_mode_only_suggests_and_logs_manual_trades(tmp_root):
    eng = make(tmp_root, mode="manual")
    r = eng.run_once(payload(ctx(action="BUY")))
    assert not r["fills"] and r["suggestions"] and not eng.state.positions()
    res = eng.manual_trade("TEST-USDT", "buy", 2, 100.0, ctx())
    assert res["ok"] and res["fill"]["model"] == "manual" and eng.state.position("TEST-USDT")["qty"] == 2


def test_carry_remainder_on_partial_fill(tmp_root):
    eng = make(tmp_root, sizing="fixed_fraction", fixed_fraction=0.2)
    eng.sim["max_participation"] = 0.5
    eng.broker.sim["max_participation"] = 0.5
    eng.sim["remainder"] = "carry"
    r = eng.run_once(payload(ctx(close=100.0, action="BUY", avg_volume=100.0, atr_pct=0.05)))
    f = r["fills"][0]
    assert f["qty"] == pytest.approx(50.0) and f["fill_ratio"] < 1
    carried = eng.state.rows("SELECT * FROM orders WHERE status='carried'")
    assert len(carried) == 1 and carried[0]["qty"] == pytest.approx(200.0 - 50.0)


def test_notifier_called_with_mocked_http_and_secrets_never_logged(tmp_root):
    calls = []

    def fake_post(url, body, headers):
        calls.append((url, json.loads(body)))
        if "hooks.example.com" in url:
            raise ConnectionError(f"failed to reach {url}")  # error text contains the secret URL
        return 200

    eng = make(tmp_root, env=dict(SECRETS), http_post=fake_post, sizing="fixed_fraction", fixed_fraction=0.1)
    eng.run_once(payload(ctx(action="BUY")))
    eng.manual_trade("TEST-USDT", "sell", 1, 101.0, ctx())
    assert len(calls) == 4  # 2 trades x (telegram + webhook)
    assert calls[0][0].startswith("https://api.telegram.org/bot") and calls[0][1]["chat_id"] == SECRETS["TELEGRAM_CHAT_ID"]
    assert "TEST-USDT" in calls[0][1]["text"]
    eng.log.write("debug_probe", note=f"key={SECRETS['BINANCE_API_KEY']} token={SECRETS['TELEGRAM_BOT_TOKEN']}")
    text = (tmp_root / "logs" / "decisions.jsonl").read_text(encoding="utf-8")
    for v in SECRETS.values():
        assert v not in text
    assert '"webhook": "error:ConnectionError"' in text and "***" in text


class FakeCCXT:
    def __init__(self):
        self.sandbox = None
        self.apiKey = self.secret = None

    def set_sandbox_mode(self, on):
        self.sandbox = on

    def create_order(self, symbol, typ, side, qty, price=None):
        return {"id": "1", "status": "closed", "filled": qty, "average": 101.0, "fee": {"cost": 0.1}}


def test_ccxt_adapter_sandbox_default_and_live_requires_confirmation(tmp_root):
    from execution.logger import DecisionLog
    from execution.env import secret_values
    cfg = load_cfg(tmp_root)
    log = DecisionLog(tmp_root / "logs" / "ccxt.jsonl", secret_values(SECRETS))
    ex = FakeCCXT()
    b = CCXTBroker(cfg, {}, SECRETS, log=log, exchange_obj=ex)
    assert ex.sandbox is True and not b.is_live and ex.apiKey == SECRETS["BINANCE_API_KEY"]
    f = b.execute("BTC", "buy", 1.0, {"symbol": "BTC/USDT", "close": 100.0})
    assert f.model == "exchange_sandbox" and f.impact_cost == pytest.approx(1.0)
    text = (tmp_root / "logs" / "ccxt.jsonl").read_text()
    assert SECRETS["BINANCE_API_KEY"] not in text and '"has_keys": true' in text
    cfg["ccxt"]["live_trading"] = True
    with pytest.raises(LiveTradingNotConfirmed):
        CCXTBroker(cfg, {}, SECRETS, exchange_obj=FakeCCXT())
    cfg["ccxt"]["live_confirm"] = "I_UNDERSTAND_THIS_USES_REAL_MONEY"
    with pytest.raises(LiveTradingNotConfirmed):  # env confirmation still missing
        CCXTBroker(cfg, {}, SECRETS, exchange_obj=FakeCCXT())
    live = CCXTBroker(cfg, {}, {**SECRETS, "CONFIRM_LIVE_TRADING": "yes"}, exchange_obj=FakeCCXT())
    assert live.is_live and live.ex.sandbox is None
