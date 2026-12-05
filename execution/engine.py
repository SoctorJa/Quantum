"""Execution engine shared by all three modes.

- manual:    signals are logged/shown only; the user trades and may log trades.
- semi_auto: risk-checked orders are queued as `pending`; confirm/reject each.
- auto:      risk-checked orders are executed immediately (autotrader / daily run).

All modes read the same output/signals.json (`assets` section, schema v2).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from execution.costs import estimate_round_trip_bps, funding_payment, funding_times
from execution.logger import DecisionLog, now_iso
from execution.risk import RiskManager
from execution.state import State, today

ROOT = Path(__file__).resolve().parent.parent
MODES = ("manual", "semi_auto", "auto")


def load_signals(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


class ExecutionEngine:
    def __init__(self, cfg: dict[str, Any], state: State, broker: Any, log: DecisionLog,
                 notifier: Any, fees: dict[str, Any], mode: str | None = None,
                 funding_provider: Callable[[dict[str, Any]], float | None] | None = None,
                 root: Path | None = None):
        self.cfg = cfg
        self.state = state
        self.broker = broker
        self.log = log
        self.notifier = notifier
        self.fees = fees
        self.root = Path(root) if root else ROOT
        self.mode = mode or state.get("mode") or cfg.get("mode", "manual")
        if self.mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.risk = RiskManager(cfg, state, self.root)
        self.funding_provider = funding_provider
        self.sim = cfg.get("simulation", {})

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @staticmethod
    def contexts(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return dict(payload.get("assets") or {})

    def equity(self, ctxs: dict[str, dict[str, Any]]) -> tuple[float, float]:
        value = 0.0
        for p in self.state.positions():
            mark = (ctxs.get(p["asset"]) or {}).get("close") or p.get("last_mark") or p["entry_mid"]
            value += p["qty"] * float(mark)
        return self.state.cash + value, value

    def _record_equity(self, ctxs) -> float:
        eq, pv = self.equity(ctxs)
        for p in self.state.positions():
            c = (ctxs.get(p["asset"]) or {}).get("close")
            if c:
                self.state.update("positions", "asset", p["asset"], {"last_mark": float(c)})
        self.state.record_equity(eq, self.state.cash, pv)
        return eq

    def _tradeable(self, asset: str, ctx: dict[str, Any]) -> bool:
        return not ctx.get("synthetic") or bool(self.cfg.get("trade_synthetic", False))

    # ------------------------------------------------------------------
    # funding
    # ------------------------------------------------------------------
    def accrue_funding(self, ctxs, now: datetime | None = None) -> list[dict[str, Any]]:
        f_cfg = self.sim.get("funding", {}) or {}
        if not f_cfg.get("enabled", True):
            return []
        now = now or datetime.now(timezone.utc)
        out = []
        for p in self.state.positions():
            if p.get("instrument") != "perp":
                continue
            ctx = ctxs.get(p["asset"]) or {}
            last = datetime.fromisoformat(p["last_funding_ts"] or p["opened_at"])
            times = funding_times(last, now)
            if not times:
                continue
            rate = None
            if self.funding_provider and f_cfg.get("fetch_live", True):
                try:
                    rate = self.funding_provider(ctx)
                except Exception:
                    rate = None
            src = "live" if rate is not None else "default"
            rate = float(rate if rate is not None else f_cfg.get("default_rate_8h", 0.0001))
            mark = float(ctx.get("close") or p.get("last_mark") or p["entry_mid"])
            amt = funding_payment(p["qty"], mark, rate, len(times))
            self.state.add_cash(-amt)
            self.state.add_cost(p["asset"], "funding", amt, f"{len(times)}x{rate:.6f} ({src})")
            self.state.update("positions", "asset", p["asset"],
                              {"funding_paid": (p.get("funding_paid") or 0.0) + amt, "last_funding_ts": now.isoformat()})
            rec = self.log.write("funding_accrued", asset=p["asset"], intervals=len(times), rate_8h=rate,
                                 rate_source=src, amount=amt)
            out.append(rec)
        return out

    # ------------------------------------------------------------------
    # order lifecycle
    # ------------------------------------------------------------------
    def create_order(self, asset, side, qty, reason, meta, status) -> int:
        oid = self.state.insert("orders", {
            "ts": now_iso(), "day": today(), "asset": asset, "side": side, "qty": qty,
            "order_type": self.cfg.get("order_type", "market"), "limit_price": meta.get("limit_price"),
            "status": status, "mode": self.mode, "reason": reason, "meta": json.dumps(meta, default=str),
            "decided_at": None})
        self.log.write("order_created", order_id=oid, asset=asset, side=side, qty=qty, status=status,
                       mode=self.mode, reason=reason)
        return oid

    def pending_orders(self) -> list[dict[str, Any]]:
        rows = self.state.rows("SELECT * FROM orders WHERE status='pending' ORDER BY id")
        for r in rows:
            r["meta"] = json.loads(r["meta"] or "{}")
        return rows

    def reject(self, order_id: int, by: str = "user") -> dict[str, Any]:
        self.state.update("orders", "id", order_id, {"status": "rejected", "decided_at": now_iso()})
        return self.log.write("order_rejected", order_id=order_id, by=by)

    def confirm(self, order_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        rows = self.state.rows("SELECT * FROM orders WHERE id=?", (order_id,))
        if not rows or rows[0]["status"] != "pending":
            return {"ok": False, "error": "order not pending"}
        o = rows[0]
        meta = json.loads(o["meta"] or "{}")
        ctxs = self.contexts(payload) if payload else {}
        ctx = {**meta.get("ctx", {}), **(ctxs.get(o["asset"]) or {})}
        # Re-check risk at confirmation time (conditions may have changed).
        eq, _ = self.equity(ctxs)
        if o["side"] == "buy":
            chk = self.risk.check_entry(o["asset"], o["qty"], float(ctx.get("close")), eq, float(meta.get("score", 0)),
                                        ctx.get("atr_pct"), meta.get("est_cost"), meta.get("est_cost_cash", 0.0))
        else:
            chk = self.risk.check_exit()
        self.log.write("risk_check", order_id=order_id, asset=o["asset"], side=o["side"], stage="confirm", **chk)
        if not chk["ok"]:
            self.state.update("orders", "id", order_id, {"status": "rejected", "decided_at": now_iso()})
            self.log.write("order_rejected", order_id=order_id, by="risk", reasons=chk["reasons"])
            return {"ok": False, "error": "risk check failed", "reasons": chk["reasons"]}
        self.state.update("orders", "id", order_id, {"status": "confirmed", "decided_at": now_iso()})
        self.log.write("order_confirmed", order_id=order_id, by="user")
        fill = self.execute_order(order_id, ctx)
        self._record_equity(ctxs) if ctxs else None
        return {"ok": True, "fill": fill}

    def execute_order(self, order_id: int, ctx: dict[str, Any]) -> dict[str, Any] | None:
        o = self.state.rows("SELECT * FROM orders WHERE id=?", (order_id,))[0]
        meta = json.loads(o["meta"] or "{}")
        asset, side, qty = o["asset"], o["side"], float(o["qty"])
        if side == "sell":
            pos = self.state.position(asset)
            if not pos:
                self.state.update("orders", "id", order_id, {"status": "canceled"})
                self.log.write("order_canceled", order_id=order_id, reason="no position")
                return None
            qty = min(qty, pos["qty"])
        exec_ctx = dict(ctx)
        if meta.get("ref_price"):
            exec_ctx["ref_price"] = meta["ref_price"]
        try:
            if meta.get("no_book") and hasattr(self.broker, "book_provider"):
                saved, self.broker.book_provider = self.broker.book_provider, None
                try:
                    fill = self.broker.execute(asset, side, qty, exec_ctx, o["order_type"], o["limit_price"])
                finally:
                    self.broker.book_provider = saved
            else:
                fill = self.broker.execute(asset, side, qty, exec_ctx, o["order_type"], o["limit_price"])
        except Exception as err:
            self.state.update("orders", "id", order_id, {"status": "error"})
            self.log.write("order_error", order_id=order_id, asset=asset, error=f"{type(err).__name__}: {str(err)[:200]}")
            return None
        if fill.qty <= 0:
            self.state.update("orders", "id", order_id, {"status": "unfilled"})
            self.log.write("order_unfilled", order_id=order_id, asset=asset, notes=fill.notes)
            return None
        result = self.apply_fill(order_id, fill, meta, ctx, o["reason"])
        status = "filled" if fill.fill_ratio >= 0.999 else "partially_filled"
        self.state.update("orders", "id", order_id, {"status": status})
        remaining = qty - fill.qty
        if remaining > 1e-12:
            carry = side == "sell" or self.sim.get("remainder", "cancel") == "carry"
            if carry:
                new_meta = {**meta, "carried_from": order_id}
                self.create_order(asset, side, remaining, f"未成交余量（来自订单 #{order_id}）", new_meta, "carried")
            else:
                self.log.write("remainder_canceled", order_id=order_id, asset=asset, remaining=remaining)
        return result

    def apply_fill(self, order_id, fill, meta, ctx, reason) -> dict[str, Any]:
        asset = fill.asset
        self.state.add_cash(fill.cash_flow())
        for kind, amt in (("fee", fill.fee), ("spread", fill.spread_cost), ("impact", fill.impact_cost)):
            self.state.add_cost(asset, kind, amt, f"fill/order {order_id}")
        fd = fill.to_dict()
        self.state.insert("fills", {
            "ts": now_iso(), "day": today(), "order_id": order_id, "asset": asset, "side": fill.side,
            "requested_qty": fill.requested_qty, "qty": fill.qty, "fill_ratio": fill.fill_ratio, "mid": fill.mid,
            "price": fill.price, "fee": fill.fee, "spread_cost": fill.spread_cost, "impact_cost": fill.impact_cost,
            "liquidity": fill.liquidity, "model": fill.model, "mode": self.mode,
            "broker": getattr(self.broker, "name", "paper"), "reason": reason, "notes": "; ".join(fill.notes)})
        trade = None
        pos = self.state.position(asset)
        if fill.side == "buy":
            entry_cash = fill.qty * fill.price + fill.fee
            if pos:  # carried remainder adds to the position
                q = pos["qty"] + fill.qty
                rec = {**pos, "qty": q,
                       "entry_mid": (pos["entry_mid"] * pos["qty"] + fill.mid * fill.qty) / q,
                       "entry_cash": pos["entry_cash"] + entry_cash, "entry_fee": pos["entry_fee"] + fill.fee,
                       "entry_spread": pos["entry_spread"] + fill.spread_cost,
                       "entry_impact": pos["entry_impact"] + fill.impact_cost}
            else:
                rec = {"asset": asset, "kind": ctx.get("kind"), "venue": ctx.get("venue"),
                       "instrument": ctx.get("instrument", "spot"), "qty": fill.qty, "entry_mid": fill.mid,
                       "entry_cash": entry_cash, "entry_fee": fill.fee, "entry_spread": fill.spread_cost,
                       "entry_impact": fill.impact_cost, "funding_paid": 0.0, "stop": meta.get("stop"),
                       "take_profit": meta.get("take_profit"), "opened_at": datetime.now(timezone.utc).isoformat(),
                       "last_funding_ts": datetime.now(timezone.utc).isoformat(), "last_mark": fill.mid,
                       "synthetic": int(bool(ctx.get("synthetic")))}
            self.state.upsert_position(rec)
        else:
            f = fill.qty / pos["qty"]
            e_fee, e_spr, e_imp = pos["entry_fee"] * f, pos["entry_spread"] * f, pos["entry_impact"] * f
            e_cash, e_fund = pos["entry_cash"] * f, (pos.get("funding_paid") or 0.0) * f
            gross = (fill.mid - pos["entry_mid"]) * fill.qty
            fees, spread, impact = e_fee + fill.fee, e_spr + fill.spread_cost, e_imp + fill.impact_cost
            net = gross - fees - spread - impact - e_fund
            trade = {"asset": asset, "opened_at": pos["opened_at"], "closed_at": now_iso(), "day": today(),
                     "qty": fill.qty, "entry_mid": pos["entry_mid"], "exit_mid": fill.mid,
                     "entry_price": (e_cash - e_fee) / fill.qty, "exit_price": fill.price, "gross": gross,
                     "fees": fees, "spread": spread, "impact": impact, "funding": e_fund, "net": net,
                     "exit_reason": reason}
            trade["id"] = self.state.insert("trades", trade)
            left = pos["qty"] - fill.qty
            if left <= 1e-12:
                self.state.delete_position(asset)
            else:
                self.state.update("positions", "asset", asset, {
                    "qty": left, "entry_cash": pos["entry_cash"] - e_cash, "entry_fee": pos["entry_fee"] - e_fee,
                    "entry_spread": pos["entry_spread"] - e_spr, "entry_impact": pos["entry_impact"] - e_imp,
                    "funding_paid": (pos.get("funding_paid") or 0.0) - e_fund})
        evt = self.log.write("order_filled", order_id=order_id, mode=self.mode, broker=getattr(self.broker, "name", "paper"),
                             asset=asset, side=fill.side, qty=fill.qty, price=fill.price, mid=fill.mid, fee=fill.fee,
                             spread=fill.spread_cost, impact=fill.impact_cost, model=fill.model,
                             fill_ratio=fill.fill_ratio, reason=reason, notes=fill.notes,
                             net_pnl=trade["net"] if trade else None, synthetic=bool(ctx.get("synthetic")))
        if self.notifier is not None:
            self.notifier.notify_trade(evt)
        return {"fill": fd, "trade": trade}

    # ------------------------------------------------------------------
    # manual trade logging (MANUAL mode)
    # ------------------------------------------------------------------
    def manual_trade(self, asset: str, side: str, qty: float, price: float, ctx: dict[str, Any] | None = None,
                     note: str = "") -> dict[str, Any]:
        from execution.costs import FillResult, compute_fee
        ctx = ctx or {}
        side = side.lower()
        if side == "sell":
            pos = self.state.position(asset)
            if not pos:
                return {"ok": False, "error": "no position to sell"}
            qty = min(qty, pos["qty"])
        fee = compute_fee(self.fees, ctx.get("venue", "default"), ctx.get("instrument", "spot"), "taker", side, qty, price)
        fill = FillResult(asset, side, qty, qty, price, price, fee, 0.0, 0.0, "taker", "manual", 1.0,
                          ["user-logged trade at user price; only the fee is modelled"])
        oid = self.create_order(asset, side, qty, note or "手动记录的交易", {"manual": True}, "filled")
        res = self.apply_fill(oid, fill, {"stop": None, "take_profit": None}, ctx, note or "手动记录的交易")
        return {"ok": True, **res}

    # ------------------------------------------------------------------
    # main loop step
    # ------------------------------------------------------------------

    @staticmethod
    def signal_bar(ctx: dict[str, Any]) -> str:
        """Canonical signal-bar timestamp used for dedupe (empty if unknown)."""
        return str(ctx.get("date") or "").strip()

    def _record_signal(self, asset: str, ctx: dict[str, Any], action: str, result: str) -> None:
        self.state.record_signal_action(
            asset, self.signal_bar(ctx), action, result,
            close=ctx.get("close"), source=ctx.get("source"),
        )

    def _already_acted(self, asset: str, ctx: dict[str, Any], action: str) -> dict[str, Any] | None:
        return self.state.already_acted(asset, self.signal_bar(ctx), action)

    def run_once(self, payload: dict[str, Any]) -> dict[str, Any]:
        ctxs = self.contexts(payload)
        report: dict[str, Any] = {"mode": self.mode, "broker": getattr(self.broker, "name", "paper"),
                                  "started_at": now_iso(), "fills": [], "trades": [], "rejections": [],
                                  "pending": [], "halts": [], "signals": []}
        self.log.write("run_start", mode=self.mode, broker=report["broker"], signals_generated_at=payload.get("generated_at"),
                       assets=list(ctxs))
        if self.risk.kill_switch_on():
            self.log.write("halt", kind="kill_switch", reason="kill switch 已开启，本次不下任何订单")
            report["halts"].append({"kind": "kill_switch"})
        report["funding"] = self.accrue_funding(ctxs)
        eq = self._record_equity(ctxs)
        for h in self.risk.evaluate_halts(eq):
            self.log.write("halt", **h)
            report["halts"].append(h)

        # 1) carried remainders
        for o in self.state.rows("SELECT * FROM orders WHERE status='carried' ORDER BY id"):
            ctx = ctxs.get(o["asset"])
            if not ctx or self.mode != "auto":
                continue
            blocked = self.risk.kill_switch_on() or (o["side"] == "buy" and self.state.active_halts())
            if blocked:
                self.state.update("orders", "id", o["id"], {"status": "canceled"})
                self.log.write("order_canceled", order_id=o["id"], reason="halted / kill switch")
                continue
            r = self.execute_order(o["id"], ctx)
            if r:
                report["fills"].append(r["fill"])
                if r["trade"]:
                    report["trades"].append(r["trade"])

        # 2) stop-loss / take-profit on open positions
        for p in self.state.positions():
            ctx = ctxs.get(p["asset"])
            if not ctx:
                continue
            low = float(ctx.get("recent_low") or ctx.get("low") or ctx["close"])
            high = float(ctx.get("recent_high") or ctx.get("high") or ctx["close"])
            hit, ref, why = None, None, None
            if p.get("stop") and low <= p["stop"]:
                hit, ref, why = "stop_loss", min(float(p["stop"]), high), f"触发止损 {p['stop']:.6g}"
            elif p.get("take_profit") and high >= p["take_profit"]:
                hit, ref, why = "take_profit", max(float(p["take_profit"]), low), f"触发止盈 {p['take_profit']:.6g}"
            if not hit:
                continue
            chk = self.risk.check_exit()
            self.log.write("risk_check", asset=p["asset"], side="sell", stage=hit, **chk)
            if not chk["ok"]:
                report["rejections"].append({"asset": p["asset"], "side": "sell", "reasons": chk["reasons"]})
                continue
            r = self._dispatch(p["asset"], "sell", p["qty"], why, {"ref_price": ref, "no_book": True, "ctx": ctx}, ctx, report)
            if r and r.get("trade"):
                report["trades"].append(r["trade"])

        # 3) new signals — each (asset, signal-bar timestamp, action) is acted
        # on at most once, so the 15-minute loop and the 23:00 daily run cannot
        # double-trade the same candle, and a still-open bar is not spammed.
        for asset, ctx in ctxs.items():
            action = str(ctx.get("action") or "HOLD").upper()
            bar_ts = self.signal_bar(ctx)
            seen = {"asset": asset, "action": action, "score": ctx.get("score"), "label": ctx.get("label"),
                    "close": ctx.get("close"), "synthetic": bool(ctx.get("synthetic")), "source": ctx.get("source"),
                    "bar_ts": bar_ts or None}
            self.log.write("signal_seen", **seen)
            report["signals"].append(seen)
            if action == "HOLD":
                continue
            prior = self._already_acted(asset, ctx, action)
            if prior:
                self.log.write("signal_deduped", asset=asset, action=action, bar_ts=bar_ts,
                               previous_at=prior.get("acted_at"), previous_result=prior.get("result"))
                report.setdefault("deduped", []).append({"asset": asset, "action": action, "bar_ts": bar_ts,
                                                         "previous_result": prior.get("result")})
                continue
            if not self._tradeable(asset, ctx):
                self.log.write("signal_skipped", asset=asset, bar_ts=bar_ts,
                               reason="合成数据不参与模拟交易 (trade_synthetic: false)")
                self._record_signal(asset, ctx, action, "skipped")
                continue
            pos = self.state.position(asset)
            if action == "SELL" and not pos:
                self.log.write("no_action", asset=asset, bar_ts=bar_ts, reason="卖出信号但没有持仓（只做多，不做空）")
                self._record_signal(asset, ctx, action, "no_action")
                continue
            if action == "BUY" and pos:
                self.log.write("no_action", asset=asset, bar_ts=bar_ts, reason="买入信号但已有持仓（不加仓）")
                self._record_signal(asset, ctx, action, "no_action")
                continue
            if action == "BUY" and not pos:
                n_rej = len(report["rejections"])
                n_pend = len(report.get("pending") or [])
                self._plan_entry(asset, ctx, report)
                if len(report["rejections"]) > n_rej:
                    result = "rejected"
                elif len(report.get("pending") or []) > n_pend:
                    result = "pending"
                else:
                    result = "acted"
                self._record_signal(asset, ctx, action, result)
            elif action == "SELL" and pos:
                chk = self.risk.check_exit()
                self.log.write("risk_check", asset=asset, side="sell", stage="signal", **chk)
                if chk["ok"]:
                    r = self._dispatch(asset, "sell", pos["qty"], f"信号卖出：{ctx.get('label_zh', '')} 评分 {ctx.get('score')}",
                                       {"ctx": ctx}, ctx, report)
                    if r and r.get("trade"):
                        report["trades"].append(r["trade"])
                    self._record_signal(asset, ctx, action, "acted")
                else:
                    report["rejections"].append({"asset": asset, "side": "sell", "reasons": chk["reasons"]})
                    self._record_signal(asset, ctx, action, "rejected")

        eq = self._record_equity(ctxs)
        for h in self.risk.evaluate_halts(eq):
            self.log.write("halt", **h)
            report["halts"].append(h)
        report["equity"] = eq
        report["finished_at"] = now_iso()
        self.log.write("run_end", mode=self.mode, equity=eq, fills=len(report["fills"]),
                       rejections=len(report["rejections"]), pending=len(report["pending"]))
        return report

    def _plan_entry(self, asset, ctx, report):
        eq, _ = self.equity({asset: ctx})
        mid = float(ctx["close"])
        sz = self.risk.size(eq, mid, ctx.get("atr"))
        book = self.broker.get_book(ctx) if hasattr(self.broker, "get_book") else None
        if book and book.get("bids") and book.get("asks"):
            mid = (float(book["bids"][0][0]) + float(book["asks"][0][0])) / 2.0
            sz = self.risk.size(eq, mid, ctx.get("atr"))
        rate = None
        if ctx.get("instrument") == "perp":
            rate = (self.funding_provider(ctx) if self.funding_provider else None) or \
                   (self.sim.get("funding", {}) or {}).get("default_rate_8h", 0.0001)
        hold_hours = float(self.cfg.get("risk", {}).get("expected_hold_bars", 6)) * 24.0 / float(ctx.get("bars_per_day") or 1)
        est = estimate_round_trip_bps(sz["qty"], mid, ctx, self.sim, self.fees, book, rate, hold_hours)
        est_cash = est["entry_bps"] / 1e4 * sz["qty"] * mid
        chk = self.risk.check_entry(asset, sz["qty"], mid, eq, float(ctx.get("score") or 0), ctx.get("atr_pct"), est, est_cash)
        self.log.write("risk_check", asset=asset, side="buy", stage="signal", qty=sz["qty"], sizing=sz["note"],
                       est_cost=est, **chk)
        if not chk["ok"]:
            report["rejections"].append({"asset": asset, "side": "buy", "reasons": chk["reasons"], "checks": chk["checks"]})
            return None
        meta = {"stop": sz["stop"], "take_profit": sz["take_profit"], "score": ctx.get("score"), "est_cost": est,
                "est_cost_cash": est_cash, "sizing": sz["note"], "ctx": ctx}
        reason = f"信号买入：{ctx.get('label_zh', '')} 评分 {ctx.get('score')}；{sz['note']}"
        return self._dispatch(asset, "buy", sz["qty"], reason, meta, ctx, report)

    def _dispatch(self, asset, side, qty, reason, meta, ctx, report):
        if self.mode == "manual":
            self.log.write("manual_signal", asset=asset, side=side, suggested_qty=qty, reason=reason,
                           note="手动模式：只提示信号，不下单")
            report.setdefault("suggestions", []).append({"asset": asset, "side": side, "qty": qty, "reason": reason})
            return None
        if self.mode == "semi_auto":
            dup = [o for o in self.pending_orders() if o["asset"] == asset and o["side"] == side]
            if dup:
                return None
            oid = self.create_order(asset, side, qty, reason, meta, "pending")
            report["pending"].append({"order_id": oid, "asset": asset, "side": side, "qty": qty})
            return None
        oid = self.create_order(asset, side, qty, reason, meta, "submitted")
        r = self.execute_order(oid, ctx)
        if r:
            report["fills"].append(r["fill"])
        return r
