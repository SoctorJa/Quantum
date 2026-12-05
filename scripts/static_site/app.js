// Static snapshot frontend — loads precomputed JSON from data/
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const dataUrl = (p) => new URL(p, window.location.href).toString();
const api = async (path) => {
  const r = await fetch(dataUrl(path));
  if (!r.ok) throw new Error("无法加载 " + path + " (" + r.status + ")");
  return r.json();
};
const fmt = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x) ? "—" : Number(x).toLocaleString("zh-CN", { maximumFractionDigits: d, minimumFractionDigits: d }));
const pct = (x, d = 2) => (x === null || x === undefined ? "—" : (x * 100).toFixed(d) + "%");
const sig = (x) => (x === null || x === undefined ? "—" : Number(x).toPrecision(6).replace(/\.?0+$/, ""));
const cls = (x) => (x > 0 ? "pos" : x < 0 ? "neg" : "neu");
const toast = (m) => { const t = $("#toast"); t.textContent = m; t.style.display = "block"; clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = "none"), 3500); };
const TF_ZH = { "1h": "1小时", "4h": "4小时", "1d": "日线", "1w": "周线", "1M": "月线" };
const STATUS_ZH = { up: "向上", down: "向下", neutral: "中性", mixed: "分歧", insufficient: "数据不足" };
const safe = (id) => encodeURIComponent(id);

$$(".tab").forEach((b) => b.addEventListener("click", () => {
  $$(".tab").forEach((x) => x.classList.remove("active")); b.classList.add("active");
  $$(".page").forEach((p) => p.classList.remove("active")); $("#tab-" + b.dataset.tab).classList.add("active");
  if (b.dataset.tab === "corr") loadCorr();
  if (b.dataset.tab === "chart") resizeCharts();
}));

const LWC = window.LightweightCharts;
const baseOpts = {
  layout: { background: { color: "#161b22" }, textColor: "#8b97a7" },
  grid: { vertLines: { color: "#1f2733" }, horzLines: { color: "#1f2733" } },
  rightPriceScale: { borderColor: "#2a3240", minimumWidth: 80 },
  timeScale: { borderColor: "#2a3240", timeVisible: true, secondsVisible: false },
  crosshair: { mode: 0 },
};
let charts = {}, S = {}, priceLines = [], assets = [], meta = {}, cur = { asset: null, tf: null }, lastChart = null, btAll = [], btSort = { k: "sharpe", dir: -1 };

function initCharts() {
  if (!LWC) { $("#c-price").textContent = "无法加载图表库（需要访问 unpkg 或 jsDelivr CDN）"; return; }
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
  const all = Object.values(charts); let syncing = false;
  all.forEach((c) => c.timeScale().subscribeVisibleLogicalRangeChange((r) => {
    if (syncing || !r) return; syncing = true; all.forEach((o) => o !== c && o.timeScale().setVisibleLogicalRange(r)); syncing = false;
  }));
  window.addEventListener("resize", resizeCharts);
}
function resizeCharts() {
  Object.entries(charts).forEach(([k, c]) => { const el = $("#c-" + k); if (el) c.applyOptions({ width: el.clientWidth, height: el.clientHeight }); });
}
const ovOn = (k) => $(`.ov[value="${k}"]`).checked;

async function boot() {
  meta = await api("data/meta.json");
  assets = await api("data/assets.json");
  const info = $("#snapInfo");
  if (info) info.textContent = "快照时间：" + (meta.generated_at || "—") + (meta.note ? " · " + meta.note : "");
  const about = $("#aboutMeta");
  if (about) about.textContent = "生成时间：" + (meta.generated_at || "—") + " · " + (meta.note || "");
  const opt = (a) => `<option value="${a.id}">${a.kind === "stock" ? "股票" : "加密"} · ${a.id}${a.synthetic ? " (合成)" : ""}</option>`;
  $("#asset").innerHTML = assets.map(opt).join("");
  const firstReal = assets.find((a) => !a.synthetic) || assets[0];
  $("#asset").value = firstReal.id;
  $("#asset").addEventListener("change", (e) => selectAsset(e.target.value));
  $$(".ov").forEach((c) => c.addEventListener("change", () => loadChart(true)));
  selectAsset(firstReal.id);
  initBacktest();
}

function selectAsset(id) {
  const a = assets.find((x) => x.id === id); cur.asset = id;
  const exported = (meta.charts && meta.charts[id]) || a.timeframes || [];
  cur.tf = exported.includes("4h") ? "4h" : (exported[0] || a.base_timeframe);
  $("#tfs").innerHTML = exported.map((t) => `<button data-tf="${t}" class="${t === cur.tf ? "active" : ""}">${TF_ZH[t] || t}</button>`).join("");
  $$("#tfs button").forEach((b) => b.addEventListener("click", () => { cur.tf = b.dataset.tf; $$("#tfs button").forEach((x) => x.classList.toggle("active", x === b)); loadChart(); }));
  const badge = $("#assetBadge");
  badge.className = "badge" + (a.synthetic ? " syn" : "");
  badge.textContent = a.synthetic ? "⚠️ 合成数据（非真实行情）" : `公开行情 · ${a.source || ""}`;
  loadChart();
}

async function loadChart(reuse = false) {
  if (!charts.price) return;
  const d = reuse && lastChart ? lastChart : await api(`data/chart/${safe(cur.asset)}__${cur.tf}.json`);
  lastChart = d;
  S.candle.setData(d.candles);
  const ov = d.overlays, empty = [];
  S.sma20.setData(ovOn("ma") ? ov.sma20 : empty); S.sma50.setData(ovOn("ma") ? ov.sma50 : empty); S.sma200.setData(ovOn("ma") ? ov.sma200 : empty);
  S.bbU.setData(ovOn("bb") ? ov.bb_upper : empty); S.bbM.setData(ovOn("bb") ? ov.bb_mid : empty); S.bbL.setData(ovOn("bb") ? ov.bb_lower : empty);
  S.vwap.setData(ovOn("vwap") ? ov.vwap : empty);
  S.candle.setMarkers(ovOn("mk") ? d.markers : []);
  priceLines.forEach((p) => S.candle.removePriceLine(p)); priceLines = [];
  if (ovOn("fib") && d.fibonacci && d.fibonacci.levels) Object.entries(d.fibonacci.levels).forEach(([k, v]) =>
    priceLines.push(S.candle.createPriceLine({ price: v, color: "#f0b42966", lineStyle: 3, lineWidth: 1, axisLabelVisible: true, title: "Fib " + k })));
  if (ovOn("sr")) (d.support_resistance || []).forEach((l) =>
    priceLines.push(S.candle.createPriceLine({ price: l.price, color: l.kind === "support" ? "#26a69aaa" : "#ef5350aa", lineWidth: Math.min(1 + l.touches / 2, 3), lineStyle: 0, axisLabelVisible: true, title: (l.kind === "support" ? "支撑" : "阻力") + ` ×${l.touches}` })));
  S.vol.setData(d.volume); S.volma.setData(d.vol_ma); S.obv.setData(d.obv);
  S.rsi.setData(d.rsi);
  S.hist.setData(d.macd.hist); S.macd.setData(d.macd.macd); S.macdS.setData(d.macd.signal);
  if (!reuse) { resizeCharts(); charts.price.timeScale().fitContent(); loadSummary(); }
}

async function loadSummary() {
  const s = await api(`data/summary/${safe(cur.asset)}__${cur.tf}.json`);
  const icon = (v) => (v === 1 ? "🟢" : v === -1 ? "🔴" : v === 0 ? "⚪" : "·");
  $("#summary").innerHTML = `
    <div class="score ${cls(s.score)}">${s.score > 0 ? "+" : ""}${s.score} <span style="font-size:16px">${s.label_zh}</span></div>
    <div class="muted">${s.asset} · ${TF_ZH[s.timeframe] || s.timeframe} · 收盘 ${sig(s.close)} · ${String(s.date || "").slice(0, 16)}${s.synthetic ? " · ⚠️合成数据" : ""}</div>
    <div class="muted">看多 ${s.bullish} · 看空 ${s.bearish} · 中性 ${s.neutral}</div>
    <div style="margin-top:6px">${(s.votes || []).map((v) => `<div class="vote"><span>${icon(v.vote)}</span><b>${v.name}</b><span>${v.reason}</span></div>`).join("")}</div>`;
  const m = s.mtf || await api(`data/mtf/${safe(cur.asset)}.json`).catch(() => null);
  $("#mtf").innerHTML = m ? `<div class="muted">方向：<b class="${m.bias === "up" ? "pos" : m.bias === "down" ? "neg" : ""}">${STATUS_ZH[m.bias] || m.bias}</b> · 一致度 ${pct(m.agreement, 0)}</div>
    <table class="data"><tr><th>周期</th><th>趋势</th><th>RSI</th><th>K线数</th></tr>
    ${(m.timeframes || []).map((t) => `<tr><td>${TF_ZH[t.timeframe] || t.timeframe}</td><td class="${t.trend === "up" ? "pos" : t.trend === "down" ? "neg" : ""}">${STATUS_ZH[t.trend] || t.trend}</td><td>${fmt(t.rsi, 1)}</td><td>${t.bars}</td></tr>`).join("")}</table>` : "";
  const f = s.fibonacci || {};
  $("#levels").innerHTML = `<div class="muted">斐波那契（${f.trend === "up" ? "上升" : f.trend === "down" ? "下跌" : "—"}波段）</div>
    <div class="kv">${Object.entries(f.levels || {}).map(([k, v]) => `<div>${k}</div><div>${sig(v)}</div>`).join("")}</div>
    <div class="muted" style="margin-top:6px">支撑 / 阻力</div>
    <div class="kv">${(s.support_resistance || []).map((l) => `<div class="${l.kind === "support" ? "pos" : "neg"}">${l.kind === "support" ? "支撑" : "阻力"} ×${l.touches}</div><div>${sig(l.price)}</div>`).join("")}</div>`;
}

async function loadCorr() {
  const kind = $("#corrKind").value, tf = $("#corrTf").value, syn = $("#corrSyn").checked ? "1" : "0";
  try {
    const d = await api(`data/correlation/${kind}__${tf}__syn${syn}.json`);
    $("#corrNote").textContent = d.note || "";
    if (!d.matrix || !d.matrix.length) { $("#heatmap").innerHTML = "<p class='muted'>这一组合没有足够的数据。</p>"; return; }
    const color = (v) => {
      if (v === null) return "#222";
      const a = Math.min(Math.abs(v), 1);
      return v >= 0 ? `rgba(38,166,154,${0.15 + 0.85 * a})` : `rgba(239,83,80,${0.15 + 0.85 * a})`;
    };
    $("#heatmap").innerHTML = `<table><tr><th></th>${d.assets.map((a) => `<th>${a}</th>`).join("")}</tr>
      ${d.matrix.map((row, i) => `<tr><th style="text-align:right">${d.assets[i]}</th>${row.map((v) => `<td style="background:${color(v)}">${v === null ? "—" : v.toFixed(2)}</td>`).join("")}</tr>`).join("")}</table>`;
  } catch (e) {
    $("#heatmap").innerHTML = "<p class='muted'>没有这一组合的快照。</p>";
    $("#corrNote").textContent = e.message;
  }
}
["#corrKind", "#corrTf", "#corrSyn"].forEach((s) => $(s).addEventListener("change", loadCorr));

async function initBacktest() {
  const strats = await api("data/strategies.json");
  btAll = await api("data/backtest.json");
  $("#btAssets").innerHTML = assets.map((a) => `<label><input type="checkbox" value="${a.id}" checked>${a.id}</label>`).join("");
  $("#btTfs").innerHTML = ["1h", "4h", "1d", "1w"].map((t) => `<label><input type="checkbox" value="${t}" ${t === "4h" || t === "1d" ? "checked" : ""}>${TF_ZH[t]}</label>`).join("");
  $("#btStrats").innerHTML = strats.map((s) => `<label><input type="checkbox" value="${s.id}" checked>${s.name}</label>`).join("");
  $$("#btAssets input, #btTfs input, #btStrats input").forEach((el) => el.addEventListener("change", renderBt));
  renderBt();
}
const checked = (sel) => $$(sel + " input:checked").map((x) => x.value);
const BT_COLS = [["asset", "资产"], ["timeframe", "周期"], ["strategy_name", "策略"], ["total_return", "总收益", pct], ["buy_hold_return", "买入持有", pct],
  ["excess_return", "超额", pct], ["cagr", "年化 CAGR", pct], ["sharpe", "夏普", (x) => fmt(x)], ["sortino", "索提诺", (x) => fmt(x)], ["max_drawdown", "最大回撤", pct],
  ["win_rate", "胜率", (x) => pct(x, 0)], ["profit_factor", "盈亏比", (x) => (x === null ? "∞/—" : fmt(x))], ["trades", "交易数", (x) => x], ["exposure", "持仓时间", (x) => pct(x, 0)]];
function renderBt() {
  const as = new Set(checked("#btAssets")), ts = new Set(checked("#btTfs")), ss = new Set(checked("#btStrats"));
  const rows = btAll.filter((r) => as.has(r.asset) && ts.has(r.timeframe) && ss.has(r.strategy))
    .sort((a, b) => ((a[btSort.k] ?? -1e9) > (b[btSort.k] ?? -1e9) ? 1 : -1) * btSort.dir);
  $("#btStatus").textContent = `${rows.length} 组预计算结果`;
  $("#btTable").innerHTML = `<tr>${BT_COLS.map(([k, n]) => `<th data-k="${k}">${n}${btSort.k === k ? (btSort.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr>` +
    rows.map((r) => `<tr>${BT_COLS.map(([k, , f]) => {
      const v = r[k]; const txt = f ? f(v) : (k === "asset" && r.synthetic ? v + " ⚠️" : v);
      const c = ["total_return", "excess_return", "sharpe"].includes(k) ? cls(v) : "";
      return `<td class="${c}">${txt}</td>`; }).join("")}</tr>`).join("");
  $$("#btTable th").forEach((th) => th.addEventListener("click", () => { btSort = { k: th.dataset.k, dir: btSort.k === th.dataset.k ? -btSort.dir : -1 }; renderBt(); }));
}

initCharts();
boot().catch((e) => toast("加载失败：" + e.message));
