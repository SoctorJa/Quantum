// 个人量化系统 dashboard — vanilla JS + Lightweight Charts v4
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const api = async (url, opts = {}) => {
  const r = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opts });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
};
const post = (url, body) => api(url, { method: "POST", body: JSON.stringify(body || {}) });
const fmt = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x) ? "—" : Number(x).toLocaleString("zh-CN", { maximumFractionDigits: d, minimumFractionDigits: d }));
const pct = (x, d = 2) => (x === null || x === undefined ? "—" : (x * 100).toFixed(d) + "%");
const sig = (x) => (x === null || x === undefined ? "—" : Number(x).toPrecision(6).replace(/\.?0+$/, ""));
const cls = (x) => (x > 0 ? "pos" : x < 0 ? "neg" : "neu");
const toast = (m) => { const t = $("#toast"); t.textContent = m; t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), 3500); };
const TF_ZH = { "1h": "1小时", "4h": "4小时", "1d": "日线", "1w": "周线", "1M": "月线" };
const STATUS_ZH = { up: "向上", down: "向下", neutral: "中性", mixed: "分歧", insufficient: "数据不足" };

// ------------------------------------------------------------------ tabs
$$(".tab").forEach((b) => b.addEventListener("click", () => {
  $$(".tab").forEach((x) => x.classList.remove("active")); b.classList.add("active");
  $$(".page").forEach((p) => p.classList.remove("active")); $("#tab-" + b.dataset.tab).classList.add("active");
  if (b.dataset.tab === "corr") loadCorr();
  if (b.dataset.tab === "exec") loadExec();
  if (b.dataset.tab === "report") loadReport();
  if (b.dataset.tab === "chart") resizeCharts();
}));

// ------------------------------------------------------------------ charts
const LWC = window.LightweightCharts;
const baseOpts = {
  layout: { background: { color: "#161b22" }, textColor: "#8b97a7" },
  grid: { vertLines: { color: "#1f2733" }, horzLines: { color: "#1f2733" } },
  rightPriceScale: { borderColor: "#2a3240", minimumWidth: 80 },
  timeScale: { borderColor: "#2a3240", timeVisible: true, secondsVisible: false },
  crosshair: { mode: 0 },
};
let charts = {}, S = {}, priceLines = [], assets = [], cur = { asset: null, tf: null };

function initCharts() {
  if (!LWC) { $("#c-price").textContent = "无法加载图表库（需要联网访问 unpkg CDN）"; return; }
  charts.price = LWC.createChart($("#c-price"), baseOpts);
  charts.vol = LWC.createChart($("#c-vol"), baseOpts);
  charts.rsi = LWC.createChart($("#c-rsi"), baseOpts);
  charts.macd = LWC.createChart($("#c-macd"), baseOpts);
  S.candle = charts.price.addCandlestickSeries({ upColor: "#26a69a", downColor: "#ef5350", borderVisible: false, wickUpColor: "#26a69a", wickDownColor: "#ef5350" });
  const line = (c, color, w = 1, extra = {}) => charts[c].addLineSeries({ color, lineWidth: w, priceLineVisible: false, lastValueVisible: false, ...extra });
  S.sma20 = line("price", "#f0b429"); S.sma50 = line("price", "#ff8a3d"); S.sma200 = line("price", "#b07cff");
  S.bbU = line("price", "#4f8cff88"); S.bbM = line("price", "#4f8cff55", 1, { lineStyle: 2 }); S.bbL = line("price", "#4f8cff88");
  S.vwap = line("price", "#e879f9", 1, { lineStyle: 1 });
  S.vol = charts.vol.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "right" });
  S.volma = line("vol", "#f0b429");
  S.obv = charts.vol.addLineSeries({ color: "#4fd1c5", lineWidth: 1, priceScaleId: "left", priceLineVisible: false, lastValueVisible: false });
  charts.vol.applyOptions({ leftPriceScale: { visible: true, borderColor: "#2a3240" } });
  S.rsi = line("rsi", "#b07cff", 1.5);
  [70, 30].forEach((v) => S.rsi.createPriceLine({ price: v, color: v > 50 ? "#ef535088" : "#26a69a88", lineStyle: 2, lineWidth: 1, axisLabelVisible: true }));
  S.hist = charts.macd.addHistogramSeries({ priceLineVisible: false });
  S.macd = line("macd", "#4f8cff", 1.5); S.macdS = line("macd", "#ff8a3d", 1.5);
  // sync time scales
  const all = Object.values(charts); let syncing = false;
  all.forEach((c) => c.timeScale().subscribeVisibleLogicalRangeChange((r) => {
    if (syncing || !r) return; syncing = true; all.forEach((o) => o !== c && o.timeScale().setVisibleLogicalRange(r)); syncing = false;
  }));
  window.addEventListener("resize", resizeCharts);
}
function resizeCharts() {
  Object.entries(charts).forEach(([k, c]) => { const el = $("#c-" + k); c.applyOptions({ width: el.clientWidth, height: el.clientHeight }); });
}
const ovOn = (k) => $(`.ov[value="${k}"]`).checked;

async function loadAssets() {
  assets = await api("/api/assets");
  const opt = (a) => `<option value="${a.id}">${a.kind === "stock" ? "股票" : "加密"} · ${a.id}${a.synthetic ? " (合成)" : ""}</option>`;
  $("#asset").innerHTML = assets.map(opt).join("");
  $("#mtAsset").innerHTML = assets.map((a) => `<option value="${a.id}">${a.id}</option>`).join("");
  const firstReal = assets.find((a) => !a.synthetic) || assets[0];
  $("#asset").value = firstReal.id;
  selectAsset(firstReal.id);
}
function selectAsset(id) {
  const a = assets.find((x) => x.id === id); cur.asset = id;
  cur.tf = a.kind === "crypto" && a.timeframes.includes("4h") ? "4h" : a.base_timeframe;
  $("#tfs").innerHTML = a.timeframes.map((t) => `<button data-tf="${t}" class="${t === cur.tf ? "active" : ""}">${TF_ZH[t] || t}</button>`).join("");
  $$("#tfs button").forEach((b) => b.addEventListener("click", () => { cur.tf = b.dataset.tf; $$("#tfs button").forEach((x) => x.classList.toggle("active", x === b)); loadChart(); }));
  const badge = $("#assetBadge");
  badge.className = "badge" + (a.synthetic ? " syn" : "");
  badge.textContent = a.synthetic ? "⚠️ 合成数据（非真实行情）" : `真实数据 · ${a.source}`;
  $("#refreshCrypto").style.display = a.kind === "crypto" && !a.synthetic ? "" : "none";
  loadChart();
}
$("#asset").addEventListener("change", (e) => selectAsset(e.target.value));
$$(".ov").forEach((c) => c.addEventListener("change", () => loadChart(true)));
let lastChart = null;

async function loadChart(reuse = false) {
  if (!charts.price) return;
  const d = reuse && lastChart ? lastChart : await api(`/api/chart?asset=${encodeURIComponent(cur.asset)}&tf=${cur.tf}&bars=800`);
  lastChart = d;
  S.candle.setData(d.candles);
  const ov = d.overlays, empty = [];
  S.sma20.setData(ovOn("ma") ? ov.sma20 : empty); S.sma50.setData(ovOn("ma") ? ov.sma50 : empty); S.sma200.setData(ovOn("ma") ? ov.sma200 : empty);
  S.bbU.setData(ovOn("bb") ? ov.bb_upper : empty); S.bbM.setData(ovOn("bb") ? ov.bb_mid : empty); S.bbL.setData(ovOn("bb") ? ov.bb_lower : empty);
  S.vwap.setData(ovOn("vwap") ? ov.vwap : empty);
  S.candle.setMarkers(ovOn("mk") ? d.markers : []);
  priceLines.forEach((p) => S.candle.removePriceLine(p)); priceLines = [];
  if (ovOn("fib") && d.fibonacci.levels) Object.entries(d.fibonacci.levels).forEach(([k, v]) =>
    priceLines.push(S.candle.createPriceLine({ price: v, color: "#f0b42966", lineStyle: 3, lineWidth: 1, axisLabelVisible: true, title: "Fib " + k })));
  if (ovOn("sr")) d.support_resistance.forEach((l) =>
    priceLines.push(S.candle.createPriceLine({ price: l.price, color: l.kind === "support" ? "#26a69aaa" : "#ef5350aa", lineWidth: Math.min(1 + l.touches / 2, 3), lineStyle: 0, axisLabelVisible: true, title: (l.kind === "support" ? "支撑" : "阻力") + ` ×${l.touches}` })));
  S.vol.setData(d.volume); S.volma.setData(d.vol_ma); S.obv.setData(d.obv);
  S.rsi.setData(d.rsi);
  S.hist.setData(d.macd.hist); S.macd.setData(d.macd.macd); S.macdS.setData(d.macd.signal);
  if (!reuse) { resizeCharts(); charts.price.timeScale().fitContent(); }
  if (!reuse) loadSummary();
}

async function loadSummary() {
  const s = await api(`/api/summary?asset=${encodeURIComponent(cur.asset)}&tf=${cur.tf}`);
  const icon = (v) => (v === 1 ? "🟢" : v === -1 ? "🔴" : v === 0 ? "⚪" : "·");
  $("#summary").innerHTML = `
    <div class="score ${cls(s.score)}">${s.score > 0 ? "+" : ""}${s.score} <span style="font-size:16px">${s.label_zh}</span></div>
    <div class="muted">${s.asset} · ${TF_ZH[s.timeframe] || s.timeframe} · 收盘 ${sig(s.close)} · ${s.date.slice(0, 16)}${s.synthetic ? " · ⚠️合成数据" : ""}</div>
    <div class="muted">看多 ${s.bullish} · 看空 ${s.bearish} · 中性 ${s.neutral}</div>
    <div style="margin-top:6px">${s.votes.map((v) => `<div class="vote"><span>${icon(v.vote)}</span><b>${v.name}</b><span>${v.reason}</span></div>`).join("")}</div>
    <div class="kv" style="margin-top:8px">
      <div>ATR</div><div>${sig(s.readings.atr)} (${pct(s.readings.atr_pct)})</div>
      <div>年化波动率</div><div>${pct(s.readings.hv_annual, 1)}</div>
      <div>成交量/均量</div><div>${s.readings.vol_ma ? (s.readings.volume / s.readings.vol_ma).toFixed(2) + "×" : "—"}${s.readings.volume_spike ? " 🔥放量" : ""}</div>
    </div>`;
  const m = s.mtf;
  $("#mtf").innerHTML = m ? `<div class="muted">方向：<b class="${m.bias === "up" ? "pos" : m.bias === "down" ? "neg" : ""}">${STATUS_ZH[m.bias] || m.bias}</b> · 一致度 ${pct(m.agreement, 0)}</div>
    <table class="data"><tr><th>周期</th><th>趋势</th><th>RSI</th><th>K线数</th></tr>
    ${m.timeframes.map((t) => `<tr><td>${TF_ZH[t.timeframe] || t.timeframe}</td><td class="${t.trend === "up" ? "pos" : t.trend === "down" ? "neg" : ""}">${STATUS_ZH[t.trend] || t.trend}</td><td>${fmt(t.rsi, 1)}</td><td>${t.bars}</td></tr>`).join("")}</table>` : "";
  const f = s.fibonacci;
  $("#levels").innerHTML = `<div class="muted">斐波那契（${f.trend === "up" ? "上升" : "下跌"}波段，高 ${sig(f.swing_high)} / 低 ${sig(f.swing_low)}）</div>
    <div class="kv">${Object.entries(f.levels || {}).map(([k, v]) => `<div>${k}</div><div>${sig(v)}</div>`).join("")}</div>
    <div class="muted" style="margin-top:6px">支撑 / 阻力（摆动点聚类）</div>
    <div class="kv">${s.support_resistance.map((l) => `<div class="${l.kind === "support" ? "pos" : "neg"}">${l.kind === "support" ? "支撑" : "阻力"} ×${l.touches}</div><div>${sig(l.price)} (${l.distance_pct > 0 ? "+" : ""}${l.distance_pct.toFixed(2)}%)</div>`).join("")}</div>`;
}

$("#refreshCrypto").addEventListener("click", async () => {
  const a = assets.find((x) => x.id === cur.asset);
  const ex = (a.meta.EXCHANGE || "binance"), sym = a.meta.SYMBOL || "BTC/USDT";
  toast("正在抓取 " + sym + " …");
  try { const s = await post("/api/crypto/refresh", { exchange: ex, symbol: sym, timeframe: a.base_timeframe }); toast(s.ok ? `已更新 ${s.rows} 根K线` : `抓取失败，使用缓存：${s.error}`); loadChart(); }
  catch (e) { toast("失败：" + e.message); }
});

// ------------------------------------------------------------------ correlation
async function loadCorr() {
  const d = await api(`/api/correlation?kind=${$("#corrKind").value}&tf=${$("#corrTf").value}&include_synthetic=${$("#corrSyn").checked}`);
  $("#corrNote").textContent = d.note || "";
  if (!d.matrix.length) { $("#heatmap").innerHTML = "<p class='muted'>数据不足</p>"; return; }
  const color = (v) => {
    if (v === null) return "#222";
    const a = Math.min(Math.abs(v), 1);
    return v >= 0 ? `rgba(38,166,154,${0.15 + 0.85 * a})` : `rgba(239,83,80,${0.15 + 0.85 * a})`;
  };
  $("#heatmap").innerHTML = `<table><tr><th></th>${d.assets.map((a) => `<th>${a}</th>`).join("")}</tr>
    ${d.matrix.map((row, i) => `<tr><th style="text-align:right">${d.assets[i]}</th>${row.map((v) => `<td style="background:${color(v)}">${v === null ? "—" : v.toFixed(2)}</td>`).join("")}</tr>`).join("")}</table>`;
}
["#corrKind", "#corrTf", "#corrSyn"].forEach((s) => $(s).addEventListener("change", loadCorr));

// ------------------------------------------------------------------ backtest
async function initBacktest() {
  const strats = await api("/api/strategies");
  $("#btAssets").innerHTML = assets.map((a) => `<label><input type="checkbox" value="${a.id}" ${!a.synthetic || a.id === "SYN-SPY" ? "checked" : ""}>${a.id}</label>`).join("");
  $("#btTfs").innerHTML = ["1h", "4h", "1d", "1w"].map((t) => `<label><input type="checkbox" value="${t}" ${t === "4h" || t === "1d" ? "checked" : ""}>${TF_ZH[t]}</label>`).join("");
  $("#btStrats").innerHTML = strats.map((s) => `<label><input type="checkbox" value="${s.id}" checked>${s.name}</label>`).join("");
}
const checked = (sel) => $$(sel + " input:checked").map((x) => x.value).join(",");
let btRows = [], btSort = { k: "sharpe", dir: -1 };
$("#btRun").addEventListener("click", async () => {
  $("#btStatus").textContent = "计算中…";
  try {
    btRows = await api(`/api/backtest?assets=${checked("#btAssets")}&timeframes=${checked("#btTfs")}&strategies=${checked("#btStrats")}&fee_bps=${$("#btFee").value}`);
    $("#btStatus").textContent = `${btRows.length} 组结果`; renderBt();
  } catch (e) { $("#btStatus").textContent = "失败：" + e.message; }
});
const BT_COLS = [["asset", "资产"], ["timeframe", "周期"], ["strategy_name", "策略"], ["total_return", "总收益", pct], ["buy_hold_return", "买入持有", pct],
  ["excess_return", "超额", pct], ["cagr", "年化 CAGR", pct], ["sharpe", "夏普", (x) => fmt(x)], ["sortino", "索提诺", (x) => fmt(x)], ["max_drawdown", "最大回撤", pct],
  ["win_rate", "胜率", (x) => pct(x, 0)], ["profit_factor", "盈亏比", (x) => (x === null ? "∞/—" : fmt(x))], ["trades", "交易数", (x) => x], ["exposure", "持仓时间", (x) => pct(x, 0)]];
function renderBt() {
  const rows = [...btRows].sort((a, b) => ((a[btSort.k] ?? -1e9) > (b[btSort.k] ?? -1e9) ? 1 : -1) * btSort.dir);
  $("#btTable").innerHTML = `<tr>${BT_COLS.map(([k, n]) => `<th data-k="${k}">${n}${btSort.k === k ? (btSort.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr>` +
    rows.map((r) => `<tr>${BT_COLS.map(([k, , f]) => {
      const v = r[k]; const txt = f ? f(v) : (k === "asset" && r.synthetic ? v + " ⚠️" : v);
      const c = ["total_return", "excess_return", "sharpe"].includes(k) ? cls(v) : "";
      return `<td class="${c}">${txt}</td>`; }).join("")}</tr>`).join("");
  $$("#btTable th").forEach((th) => th.addEventListener("click", () => { btSort = { k: th.dataset.k, dir: btSort.k === th.dataset.k ? -btSort.dir : -1 }; renderBt(); }));
}

// ------------------------------------------------------------------ execution
const MODE_HINT = {
  manual: "手动：只显示信号和建议数量，由你自己下单，可在下方记录手动成交。",
  semi_auto: "半自动：信号通过风控后进入「待确认订单」，你点确认才会在模拟账户成交。",
  auto: "全自动：由后台进程 python -m execution.autotrader（或每日任务）读取信号自动在模拟账户执行。",
};
async function loadExec() {
  const s = await api("/api/exec/status");
  $$("#modeSeg button").forEach((b) => b.classList.toggle("active", b.dataset.mode === s.mode));
  $("#modeHint").textContent = MODE_HINT[s.mode];
  $("#brokerInfo").textContent = `券商：${s.broker.name}${s.broker.is_live ? "（⚠️ 真实资金）" : "（模拟/测试）"} · 通知渠道：${s.notify_channels.length ? s.notify_channels.join(", ") : "未配置"} · 信号时间：${s.signals_generated_at || "—"}`;
  const kb = $("#killBtn"); kb.classList.toggle("on", s.risk.kill_switch); kb.textContent = s.risk.kill_switch ? "Kill switch：已开启（点击关闭）" : "Kill switch：关闭（点击开启）";
  const c = s.costs || {}, totalCost = Object.values(c).reduce((a, b) => a + b, 0);
  $("#account").innerHTML = `<div class="kv">
    <div>净值</div><div><b>${fmt(s.equity)}</b></div><div>现金</div><div>${fmt(s.cash)}</div>
    <div>持仓市值</div><div>${fmt(s.positions_value)}</div><div>累计净盈亏</div><div class="${cls(s.equity - s.initial_cash)}">${fmt(s.equity - s.initial_cash)}</div>
    <div>已实现 毛利/净利</div><div>${fmt(s.realized_gross)} / ${fmt(s.realized_net)}</div>
    <div>累计成本</div><div>${fmt(totalCost)}（费 ${fmt(c.fee || 0)} · 价差 ${fmt(c.spread || 0)} · 冲击 ${fmt(c.impact || 0)} · 资金费 ${fmt(c.funding || 0)}）</div>
    <div>平仓交易数</div><div>${s.closed_trades}</div></div>`;
  const r = s.risk, L = r.limits;
  $("#risk").innerHTML = `<div class="kv">
    <div>今日净盈亏</div><div class="${cls(r.day_pnl_net)}">${fmt(r.day_pnl_net)} (${pct(r.day_return_net)}) / 上限 −${pct(L.max_daily_loss_pct, 1)}</div>
    <div>当前回撤</div><div>${pct(r.drawdown)} / 熔断 ${pct(L.max_drawdown_pct, 0)}</div>
    <div>今日订单</div><div>${r.orders_today} / ${L.max_orders_per_day}</div>
    <div>定仓方式</div><div>${L.sizing === "atr" ? `ATR（每笔风险 ${pct(L.risk_per_trade, 1)}，止损 ${L.atr_stop_mult}×ATR）` : `固定比例 ${pct(L.fixed_fraction, 0)}`}</div>
    <div>单资产上限</div><div>${pct(L.max_position_pct, 0)}</div>
    <div>成本过滤</div><div>预期优势 ≥ ${L.min_edge_to_cost}× 往返成本</div>
    <div>暂停/熔断</div><div>${r.halts.length ? r.halts.map((h) => `<span class="neg">${h.kind}</span>`).join(" ") : "无"}${r.kill_switch ? ' <span class="neg">KILL</span>' : ""}</div></div>`;
  $("#positions").innerHTML = s.positions.length ? `<table class="data"><tr><th>资产</th><th>数量</th><th>开仓价(中)</th><th>现价</th><th>未实现毛利</th><th>未实现净利</th><th>止损</th><th>止盈</th></tr>
    ${s.positions.map((p) => `<tr><td>${p.asset}${p.synthetic ? " ⚠️" : ""}</td><td>${sig(p.qty)}</td><td>${sig(p.entry_mid)}</td><td>${sig(p.mark)}</td><td class="${cls(p.unrealized_gross)}">${fmt(p.unrealized_gross)}</td><td class="${cls(p.unrealized_net)}">${fmt(p.unrealized_net)}</td><td>${sig(p.stop)}</td><td>${sig(p.take_profit)}</td></tr>`).join("")}</table>` : "<p class='muted'>无持仓</p>";
  const pend = await api("/api/exec/pending");
  $("#pending").innerHTML = pend.length ? `<table class="data"><tr><th>#</th><th>时间</th><th>资产</th><th>方向</th><th>数量</th><th>评分</th><th>止损</th><th>预估往返成本</th><th>原因</th><th>操作</th></tr>
    ${pend.map((o) => `<tr><td>${o.id}</td><td>${o.ts.slice(5, 16)}</td><td>${o.asset}</td><td>${o.side === "buy" ? "买入" : "卖出"}</td><td>${sig(o.qty)}</td><td>${fmt(o.score, 1)}</td><td>${sig(o.stop)}</td><td>${o.est_cost ? fmt(o.est_cost.total_bps, 1) + " bps" : "—"}</td><td style="text-align:left">${o.reason}</td>
    <td><button class="small ok" data-ok="${o.id}">确认</button> <button class="small no" data-no="${o.id}">拒绝</button></td></tr>`).join("")}</table>` : "<p class='muted'>没有待确认订单</p>";
  $$("[data-ok]").forEach((b) => b.addEventListener("click", async () => { const r = await post(`/api/exec/orders/${b.dataset.ok}/confirm`); toast(r.ok ? "已确认并成交" : "未执行：" + (r.reasons || [r.error]).join("；")); loadExec(); }));
  $$("[data-no]").forEach((b) => b.addEventListener("click", async () => { await post(`/api/exec/orders/${b.dataset.no}/reject`); toast("已拒绝"); loadExec(); }));
  const t = await api("/api/exec/trades");
  $("#fills").innerHTML = t.fills.length ? `<table class="data"><tr><th>时间</th><th>资产</th><th>方向</th><th>数量</th><th>均价</th><th>中间价</th><th>手续费</th><th>价差</th><th>冲击</th><th>成交率</th><th>模型</th><th>模式</th></tr>
    ${t.fills.map((f) => `<tr><td>${f.ts.slice(5, 19)}</td><td>${f.asset}</td><td>${f.side === "buy" ? "买入" : "卖出"}</td><td>${sig(f.qty)}</td><td>${sig(f.price)}</td><td>${sig(f.mid)}</td><td>${fmt(f.fee, 4)}</td><td>${fmt(f.spread_cost, 4)}</td><td>${fmt(f.impact_cost, 4)}</td><td>${pct(f.fill_ratio, 0)}</td><td>${f.model}</td><td>${f.mode}</td></tr>`).join("")}</table>` : "<p class='muted'>暂无成交</p>";
  const log = await api("/api/exec/log?limit=150");
  $("#log").innerHTML = log.map((e) => { const { ts, event, ...rest } = e; return `<div class="e">${ts} <span class="ev">${event}</span> ${JSON.stringify(rest)}</div>`; }).join("");
}
$$("#modeSeg button").forEach((b) => b.addEventListener("click", async () => {
  if (b.dataset.mode === "auto" && !confirm("切换到全自动？自动执行由后台 autotrader 进程完成（默认模拟账户）。")) return;
  await post("/api/exec/mode", { mode: b.dataset.mode }); toast("模式已切换"); loadExec();
}));
$("#runOnce").addEventListener("click", async () => {
  try { const r = await post("/api/exec/run_once"); toast(`完成：成交 ${r.fills.length}，待确认 ${r.pending.length}，拒绝 ${r.rejections.length}，建议 ${r.suggestions.length}`); loadExec(); }
  catch (e) { toast("失败：" + e.message); }
});
$("#killBtn").addEventListener("click", async () => { const on = !$("#killBtn").classList.contains("on"); await post("/api/exec/kill", { on }); loadExec(); });
$("#resetBreaker").addEventListener("click", async () => { if (!confirm("确认复位回撤熔断？")) return; const r = await post("/api/exec/reset_breaker"); toast(`已复位 ${r.reset} 个熔断`); loadExec(); });
$("#mtSubmit").addEventListener("click", async () => {
  try {
    const r = await post("/api/exec/manual_trade", { asset: $("#mtAsset").value, side: $("#mtSide").value, qty: +$("#mtQty").value, price: +$("#mtPrice").value, note: $("#mtNote").value });
    toast(r.ok ? "已记录" : "失败：" + r.error); loadExec();
  } catch (e) { toast("失败：" + e.message); }
});

// ------------------------------------------------------------------ report (minimal markdown -> HTML)
function md2html(md) {
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;");
  const lines = md.split("\n"); let out = [], tbl = null;
  const flush = () => { if (tbl) { out.push("<table>" + tbl.map((r, i) => "<tr>" + r.map((c) => (i ? `<td>${c}</td>` : `<th>${c}</th>`)).join("") + "</tr>").join("") + "</table>"); tbl = null; } };
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`(.+?)`/g, "<code>$1</code>");
  for (const l of lines) {
    if (/^\|/.test(l)) { if (/^\|[-| ]+\|$/.test(l)) continue; (tbl = tbl || []).push(l.slice(1, -1).split("|").map((c) => inline(c.trim()))); continue; }
    flush();
    if (/^# /.test(l)) out.push(`<h1>${inline(l.slice(2))}</h1>`);
    else if (/^## /.test(l)) out.push(`<h2>${inline(l.slice(3))}</h2>`);
    else if (/^- /.test(l)) out.push(`<div>• ${inline(l.slice(2))}</div>`);
    else if (l.trim()) out.push(`<p>${inline(l)}</p>`);
  }
  flush(); return out.join("\n");
}
async function loadReport() {
  try { const r = await api("/api/reports/daily"); $("#reportBody").innerHTML = md2html(r.markdown); $("#reportBody").classList.remove("muted"); }
  catch (e) { $("#reportBody").textContent = "还没有每日报告。运行：venv/bin/python -m daily.run"; }
}

// ------------------------------------------------------------------ boot
initCharts();
loadAssets().then(initBacktest).catch((e) => toast("加载失败：" + e.message));
