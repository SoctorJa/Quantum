"""Markdown daily summary (Chinese) with a full gross-vs-net cost breakdown."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from execution.engine import ExecutionEngine
from execution.state import today

STATUS_ZH = {"live": "实时 (CCXT)", "cached": "缓存 (实时抓取失败)", "synthetic_fallback": "⚠️ 合成数据 (回退)",
             "synthetic": "⚠️ 合成数据", "csv": "CSV 文件"}


def _n(x: Any, d: int = 2) -> str:
    if x is None:
        return "—"
    try:
        v = float(x)
        return f"{(0.0 if abs(v) < 0.5 * 10 ** -d else v):,.{d}f}"
    except (TypeError, ValueError):
        return str(x)


def _p(x: Any, d: int = 2) -> str:
    return "—" if x is None else f"{float(x) * 100:+.{d}f}%"


def _q(x: Any) -> str:
    return "—" if x is None else f"{float(x):.6g}"


def build_summary(eng: ExecutionEngine, payload: dict[str, Any], run: dict[str, Any],
                  sources: dict[str, Any], started: datetime) -> str:
    st, day = eng.state, today()
    ctxs = eng.contexts(payload)
    equity, pos_value = eng.equity(ctxs)
    init = float(st.get("initial_cash"))
    day_start = st.day_start_equity(day)
    day_net = equity - day_start
    cum_net = equity - init
    L: list[str] = []
    a = L.append

    a(f"# 每日模拟交易报告 — {day}")
    a("")
    a(f"- 生成时间：{started.strftime('%Y-%m-%d %H:%M:%S')} (Europe/Rome)")
    a(f"- 执行模式：**全自动 (AUTO)**，券商：**PAPER（本地模拟成交，没有真实下单）**")
    syn = [k for k, v in sources.items() if v.get("synthetic")]
    if syn:
        a(f"- ⚠️ 以下资产使用**合成数据**（不是真实行情），只做指标展示，默认不参与模拟交易：{', '.join(syn)}")
    a("- 本报告是规则化模拟，不是投资建议。")
    a("")

    a("## 1. 数据来源")
    a("")
    a("| 资产 | 类型 | 来源 | 状态 | 最后一根K线 (UTC) | K线数 | 备注 |")
    a("|---|---|---|---|---|---|---|")
    for k, v in sources.items():
        a(f"| {k} | {v.get('kind')} | {v.get('source')} | {STATUS_ZH.get(v.get('data_status'), v.get('data_status'))} | "
          f"{v.get('last_bar', '—')} | {v.get('bars', '—')} | {v.get('note', '') or ''} |")
    a("")

    fills = st.rows("SELECT * FROM fills WHERE day=? ORDER BY id", (day,))
    a("## 2. 今日成交")
    a("")
    if fills:
        a("| 时间 | 资产 | 方向 | 数量 | 成交均价 | 参考中间价 | 成交率 | 成本模型 | 原因 |")
        a("|---|---|---|---|---|---|---|---|---|")
        for f in fills:
            a(f"| {f['ts'][11:19]} | {f['asset']} | {'买入' if f['side'] == 'buy' else '卖出'} | {_q(f['qty'])} | {_q(f['price'])} | "
              f"{_q(f['mid'])} | {f['fill_ratio']:.0%} | {f['model']} | {f['reason']} |")
    else:
        a("今天没有成交。")
    a("")
    if run.get("rejections"):
        a("**被风控拒绝的信号：**")
        a("")
        a("| 资产 | 方向 | 原因 |")
        a("|---|---|---|")
        for r in run["rejections"]:
            a(f"| {r['asset']} | {'买入' if r['side'] == 'buy' else '卖出'} | {'；'.join(r['reasons'])} |")
        a("")

    a("## 3. 盈亏与净值（均为扣除所有成本后的净值）")
    a("")
    a(f"| 项目 | 数值 |")
    a("|---|---|")
    a(f"| 今日净盈亏 | {_n(day_net)} ({_p(day_net / day_start if day_start else 0)}) |")
    a(f"| 累计净盈亏 | {_n(cum_net)} ({_p(cum_net / init)}) |")
    a(f"| 账户净值 | {_n(equity)} |")
    a(f"| 现金 | {_n(st.cash)} |")
    a(f"| 持仓市值 (按中间价) | {_n(pos_value)} |")
    a(f"| 初始资金 | {_n(init)} |")
    a("")

    a("## 4. 毛利 vs 净利 (Gross vs Net)")
    a("")
    trades_today = st.rows("SELECT * FROM trades WHERE day=? ORDER BY id", (day,))
    a("**今日已平仓交易：**")
    a("")
    if trades_today:
        a("| 资产 | 数量 | 毛利 | 手续费 | 价差 | 冲击/滑点 | 资金费 | 净利 | 成本占毛利 | 成本 bps |")
        a("|---|---|---|---|---|---|---|---|---|---|")
        for t in trades_today:
            cost = t["fees"] + t["spread"] + t["impact"] + t["funding"]
            notional = t["qty"] * t["entry_mid"]
            a(f"| {t['asset']} | {_q(t['qty'])} | {_n(t['gross'])} | {_n(t['fees'])} | {_n(t['spread'])} | {_n(t['impact'])} | "
              f"{_n(t['funding'])} | {_n(t['net'])} | {(cost / abs(t['gross']) * 100):.1f}% | {cost / notional * 1e4:.1f} |"
              if t["gross"] else
              f"| {t['asset']} | {_q(t['qty'])} | {_n(t['gross'])} | {_n(t['fees'])} | {_n(t['spread'])} | {_n(t['impact'])} | "
              f"{_n(t['funding'])} | {_n(t['net'])} | — | {cost / notional * 1e4:.1f} |")
    else:
        a("今天没有平仓的交易。")
    a("")
    if fills:
        a("**今日每笔成交的成本：**")
        a("")
        a("| 资产 | 方向 | 名义金额(中间价) | 手续费 | 价差 | 冲击/滑点 | 合计成本 | 成本 bps | 模型 |")
        a("|---|---|---|---|---|---|---|---|---|")
        for f in fills:
            notional = f["qty"] * f["mid"]
            c = f["fee"] + f["spread_cost"] + f["impact_cost"]
            a(f"| {f['asset']} | {'买入' if f['side'] == 'buy' else '卖出'} | {_n(notional)} | {_n(f['fee'], 4)} | "
              f"{_n(f['spread_cost'], 4)} | {_n(f['impact_cost'], 4)} | {_n(c, 4)} | {c / notional * 1e4:.2f} | {f['model']} |")
        a("")
    costs = {r["kind"]: r["amt"] for r in st.rows("SELECT kind, SUM(amount) AS amt FROM costs WHERE day=? GROUP BY kind", (day,))}
    cum = {r["kind"]: r["amt"] for r in st.rows("SELECT kind, SUM(amount) AS amt FROM costs GROUP BY kind")}
    day_cost = sum(costs.values())
    cum_cost = sum(cum.values())
    traded = sum(f["qty"] * f["mid"] for f in fills)
    day_gross = day_net + day_cost
    a("**今日汇总（毛利 = 净盈亏 + 全部成本，含未实现的盯市变化）：**")
    a("")
    a("| 毛利 | 手续费 | 价差 | 冲击/滑点 | 资金费 | 成本合计 | 净盈亏 | 成本占毛利 | 成本 bps (占今日成交额) |")
    a("|---|---|---|---|---|---|---|---|---|")
    pct_txt = f"{day_cost / abs(day_gross) * 100:.1f}%" if abs(day_gross) > 1e-9 else "—"
    bps_txt = f"{day_cost / traded * 1e4:.2f}" if traded else "—"
    a(f"| {_n(day_gross)} | {_n(costs.get('fee', 0))} | {_n(costs.get('spread', 0))} | {_n(costs.get('impact', 0))} | "
      f"{_n(costs.get('funding', 0))} | {_n(day_cost)} | {_n(day_net)} | {pct_txt} | {bps_txt} |")
    a("")
    a(f"核对：毛利 {_n(day_gross)} − 成本 {_n(day_cost)} = 净盈亏 {_n(day_gross - day_cost)} ✔")
    a("")
    a(f"**累计成本拖累：** {_n(cum_cost)}（手续费 {_n(cum.get('fee', 0))}，价差 {_n(cum.get('spread', 0))}，"
      f"冲击 {_n(cum.get('impact', 0))}，资金费 {_n(cum.get('funding', 0))}），占初始资金 {cum_cost / init * 100:.3f}%。")
    a("")

    a("## 5. 当前持仓")
    a("")
    positions = st.positions()
    if positions:
        a("| 资产 | 数量 | 开仓中间价 | 现价 | 未实现毛利 | 未实现净利* | 止损 | 止盈 | 开仓时间 (UTC) |")
        a("|---|---|---|---|---|---|---|---|---|")
        for p in positions:
            mark = float((ctxs.get(p["asset"]) or {}).get("close") or p["last_mark"] or p["entry_mid"])
            ug = (mark - p["entry_mid"]) * p["qty"]
            un = p["qty"] * mark - p["entry_cash"] - (p["funding_paid"] or 0.0)
            a(f"| {p['asset']} | {_q(p['qty'])} | {_q(p['entry_mid'])} | {_q(mark)} | {_n(ug)} | {_n(un)} | "
              f"{_q(p['stop'])} | {_q(p['take_profit'])} | {str(p['opened_at'])[:16]} |")
        a("")
        a("\\* 未实现净利 = 按中间价的市值 − 实际开仓花费（含手续费、价差、冲击）− 已付资金费，未计平仓成本。")
    else:
        a("当前没有持仓。")
    a("")

    a("## 6. 各资产关键指标")
    a("")
    a("| 资产 | 数据 | 周期 | 收盘 | RSI | MACD 柱 | 多周期 | 综合评分 | 结论 | 信号 |")
    a("|---|---|---|---|---|---|---|---|---|---|")
    for k, c in ctxs.items():
        a(f"| {k} | {'⚠️合成' if c.get('synthetic') else '真实'} | {c.get('timeframe')} | {_q(c.get('close'))} | {_n(c.get('rsi'), 1)} | "
          f"{_q(c.get('macd_hist'))} | {c.get('mtf_bias')} ({_n((c.get('mtf_agreement') or 0) * 100, 0)}%) | "
          f"{_n(c.get('score'), 1)} | {c.get('label_zh')} | {c.get('action')} |")
    a("")

    a("## 7. 风险指标（基于净值）")
    a("")
    eq_hist = [r["equity"] for r in st.rows("SELECT equity FROM equity ORDER BY id")]
    peak, mdd = 0.0, 0.0
    for e in eq_hist:
        peak = max(peak, e)
        mdd = max(mdd, 1 - e / peak if peak else 0)
    all_trades = st.rows("SELECT net FROM trades")
    wins = [t["net"] for t in all_trades if t["net"] > 0]
    losses = [t["net"] for t in all_trades if t["net"] < 0]
    pf = (sum(wins) / abs(sum(losses))) if losses else None
    rs = eng.risk.status(equity)
    lim = eng.cfg.get("risk", {})
    a("| 指标 | 数值 | 限制 |")
    a("|---|---|---|")
    a(f"| 当前回撤 | {rs['drawdown'] * 100:.2f}% | 熔断 {float(lim.get('max_drawdown_pct', 0)) * 100:.0f}% |")
    a(f"| 历史最大回撤 | {mdd * 100:.2f}% | — |")
    a(f"| 今日净收益率 | {rs['day_return_net'] * 100:+.2f}% | 日亏损上限 −{float(lim.get('max_daily_loss_pct', 0)) * 100:.1f}% |")
    a(f"| 已平仓交易数 | {len(all_trades)} | — |")
    win_txt = f"{len(wins) / len(all_trades) * 100:.1f}%" if all_trades else "— (尚无平仓)"
    a(f"| 胜率 (净) | {win_txt} | — |")
    a(f"| 盈亏比 Profit factor (净) | {_n(pf) if pf is not None else ('∞' if wins else '—')} | — |")
    a(f"| 仓位暴露 (持仓市值/净值) | {pos_value / equity * 100:.1f}% | 单资产 ≤ {float(lim.get('max_position_pct', 0)) * 100:.0f}% |")
    a(f"| 今日下单数 | {rs['orders_today']} | ≤ {lim.get('max_orders_per_day')} |")
    a("")

    a("## 8. 熔断 / 暂停事件")
    a("")
    halts = st.rows("SELECT * FROM halts WHERE day=? OR active=1 ORDER BY id", (day,))
    if rs["kill_switch"]:
        a("- 🛑 Kill switch 已开启：没有发送任何订单。")
    if halts:
        for h in halts:
            a(f"- {h['ts']} · {h['kind']} · {'生效中' if h['active'] else '已解除'} · {h['reason']}")
    elif not rs["kill_switch"]:
        a("没有触发任何熔断或暂停。")
    a("")

    a("## 9. 模拟保真度说明")
    a("")
    a("- 加密货币成交：有实时盘口时按**当前**盘口逐档计算 VWAP（价差+冲击）；没有历史盘口深度，也不模拟延迟、排队位置和盘口在下单瞬间的变化。")
    a("- 止损/止盈：每天只检查一次，用最近 24 小时的最高/最低价判断是否触发，按止损价加模型成本成交，实际可能有跳空。")
    a("- 股票目前是合成数据；放入真实 CSV（data/stocks/）后才有意义。股票卖出的监管费默认未计（见 config/fees.yaml）。")
    a("- 手续费按 config/fees.yaml 的基础档位，可能与你的实际费率不同。")
    a("- 这是规则化的模拟结果，不代表真实成交，也不是投资建议。")
    a("")
    return "\n".join(L)
