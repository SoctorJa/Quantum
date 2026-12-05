"""Pre-trade risk controls, enforced before every order.

All P&L checks use NET equity: cash after every fee/spread/impact/funding
paid, plus positions marked at mid. Entries are blocked by: kill switch,
drawdown circuit breaker, daily loss halt, max orders/day, max position,
insufficient cash, and the cost-vs-edge filter. Exits are only blocked by
the kill switch (they reduce risk).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from execution.state import State, today

ROOT = Path(__file__).resolve().parent.parent


class RiskManager:
    def __init__(self, cfg: dict[str, Any], state: State, root: Path | None = None):
        self.cfg = cfg.get("risk", {})
        self.full = cfg
        self.state = state
        self.root = Path(root) if root else ROOT

    # -- switches --------------------------------------------------------
    @property
    def kill_switch_path(self) -> Path:
        return self.root / self.full.get("kill_switch_file", "KILL_SWITCH")

    def kill_switch_on(self) -> bool:
        return self.kill_switch_path.exists() or bool(self.state.get("kill_switch", False))

    # -- equity based halts ----------------------------------------------
    def evaluate_halts(self, equity: float) -> list[dict[str, Any]]:
        """Trigger daily-loss halt / drawdown breaker from current net equity."""
        events = []
        start = self.state.day_start_equity()
        day_ret = equity / start - 1.0 if start else 0.0
        lim = self.cfg.get("max_daily_loss_pct")
        if lim is not None and day_ret <= -float(lim):
            h = self.state.add_halt("daily_loss", f"净值当日 {day_ret:.2%}，超过日亏损上限 -{float(lim):.2%}，今日停止开新仓")
            if h:
                events.append(h)
        peak = float(self.state.get("peak_equity", equity))
        dd = 1.0 - equity / peak if peak else 0.0
        mdd = self.cfg.get("max_drawdown_pct")
        if mdd is not None and dd >= float(mdd):
            h = self.state.add_halt("drawdown", f"净值回撤 {dd:.2%} ≥ 熔断线 {float(mdd):.2%}，暂停交易直到手动复位")
            if h:
                events.append(h)
        return events

    def status(self, equity: float) -> dict[str, Any]:
        start = self.state.day_start_equity()
        peak = float(self.state.get("peak_equity", equity))
        return {
            "kill_switch": self.kill_switch_on(),
            "halts": self.state.active_halts(),
            "day_start_equity": start,
            "day_pnl_net": equity - start,
            "day_return_net": equity / start - 1.0 if start else 0.0,
            "peak_equity": peak,
            "drawdown": 1.0 - equity / peak if peak else 0.0,
            "orders_today": self.state.orders_today(),
            "limits": self.cfg,
        }

    # -- sizing ----------------------------------------------------------
    def size(self, equity: float, mid: float, atr: float | None) -> dict[str, Any]:
        """Quantity, stop and take-profit for a new long."""
        method = self.cfg.get("sizing", "atr")
        stop_mult = float(self.cfg.get("atr_stop_mult", 2.0))
        if method == "atr" and atr and atr > 0:
            stop_dist = atr * stop_mult
            qty = equity * float(self.cfg.get("risk_per_trade", 0.01)) / stop_dist
            note = f"ATR 定仓：风险 {float(self.cfg.get('risk_per_trade', 0.01)):.1%} 净值 / ({stop_mult}×ATR)"
        else:
            stop_dist = mid * float(self.cfg.get("stop_loss_pct", 0.05))
            qty = equity * float(self.cfg.get("fixed_fraction", 0.10)) / mid
            note = f"固定比例定仓：{float(self.cfg.get('fixed_fraction', 0.10)):.0%} 净值"
        cap_qty = equity * float(self.cfg.get("max_position_pct", 0.25)) / mid
        if qty > cap_qty:
            qty = cap_qty
            note += f"；受单资产上限 {float(self.cfg.get('max_position_pct', 0.25)):.0%} 限制"
        tp_mult = self.cfg.get("take_profit_atr_mult")
        tp = mid + float(tp_mult) * atr if tp_mult and atr else None
        return {"qty": max(qty, 0.0), "stop": mid - stop_dist, "take_profit": tp, "note": note}

    # -- checks ----------------------------------------------------------
    def check_entry(self, asset: str, qty: float, mid: float, equity: float, score: float,
                    atr_pct: float | None, est_cost: dict[str, float] | None,
                    est_cost_cash: float = 0.0) -> dict[str, Any]:
        reasons: list[str] = []
        checks: dict[str, Any] = {}
        if self.kill_switch_on():
            reasons.append("kill switch 已开启")
        halts = self.state.active_halts()
        if any(h["kind"] == "drawdown" for h in halts):
            reasons.append("回撤熔断中（需手动复位）")
        if any(h["kind"] == "daily_loss" for h in halts):
            reasons.append("今日已触发日亏损上限")
        start = self.state.day_start_equity()
        lim = self.cfg.get("max_daily_loss_pct")
        if lim is not None and start and (equity - est_cost_cash) / start - 1.0 <= -float(lim):
            reasons.append("计入预估成本后会超过日亏损上限")
        n = self.state.orders_today()
        checks["orders_today"] = n
        if n >= int(self.cfg.get("max_orders_per_day", 10)):
            reasons.append(f"今日下单数已达上限 {n}")
        if self.state.position(asset):
            reasons.append("已有持仓（不加仓）")
        if score < float(self.cfg.get("min_score_to_enter", 15)):
            reasons.append(f"综合评分 {score:.1f} 低于开仓阈值")
        notional = qty * mid
        cap = equity * float(self.cfg.get("max_position_pct", 0.25))
        checks["notional"], checks["max_notional"] = notional, cap
        if notional > cap * 1.0001:
            reasons.append("超过单资产仓位上限")
        if notional + est_cost_cash > self.state.cash:
            reasons.append("现金不足")
        if qty <= 0:
            reasons.append("计算出的数量为 0")
        if est_cost:
            hold = float(self.cfg.get("expected_hold_bars", 6))
            edge_bps = abs(score) / 100.0 * float(atr_pct or 0.0) * math.sqrt(hold) * float(self.cfg.get("edge_atr_fraction", 1.0)) * 1e4
            need = float(self.cfg.get("min_edge_to_cost", 1.5)) * est_cost["total_bps"]
            checks.update(expected_edge_bps=round(edge_bps, 2), round_trip_cost_bps=round(est_cost["total_bps"], 2),
                          required_edge_bps=round(need, 2), cost_model=est_cost.get("model"))
            if edge_bps < need:
                reasons.append(f"预期优势 {edge_bps:.1f}bps < {self.cfg.get('min_edge_to_cost', 1.5)}× 往返成本 {est_cost['total_bps']:.1f}bps")
        return {"ok": not reasons, "reasons": reasons, "checks": checks, "day": today()}

    def check_exit(self) -> dict[str, Any]:
        if self.kill_switch_on():
            return {"ok": False, "reasons": ["kill switch 已开启"], "checks": {}}
        return {"ok": True, "reasons": [], "checks": {}}
