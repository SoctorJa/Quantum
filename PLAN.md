# 个人量化分析与交易系统 — 规划（第二阶段）

本系统是**个人本地工具**：分析股票和加密货币行情、产生信号、回测、在**模拟账户**中执行。它不是交易所，不撮合他人订单，也不托管资金。**所有输出都不是投资建议。**

## 1. 总体架构

```
 数据层 (analysis/data.py)
   ├─ 股票：data/stocks/*.csv（Yahoo / 券商导出，或合成样本）
   └─ 加密：CCXT 公共行情（无需密钥）→ 缓存到 data/crypto/*.csv；断网时用缓存，再不行用合成数据并明确标注
        │
 分析层 (analysis/)
   ├─ indicators.py  SMA/EMA、RSI、MACD、布林带、成交量均线与放量、OBV、VWAP、ATR、历史波动率、斐波那契、支撑/阻力、相关矩阵
   ├─ mtf.py         多周期：日→周→月；1h→4h→1d→1w，趋势一致度
   ├─ summary.py     综合信号：10 个指标投票（权重 + 中文理由）→ 评分 −100…+100
   ├─ strategies.py / engine.py  多策略 × 多资产 × 多周期回测
   └─ feed.py        生成 output/signals.json（向后兼容 + 多资产扩展）
        │  signals.json（唯一的信号接口）
        ▼
 执行层 (execution/)
   ├─ engine.py      三种模式：手动 / 半自动 / 全自动
   ├─ risk.py        下单前风控（每一笔都检查）
   ├─ costs.py       手续费、价差、冲击、部分成交、资金费
   ├─ brokers/       PaperBroker（默认）、CCXTBroker（测试网/沙盒，真钱需多重确认）、Alpaca 存根
   ├─ state.py       SQLite：现金、持仓、订单、成交、交易、净值、成本、熔断
   ├─ logger.py      logs/decisions.jsonl（ISO 时间戳，自动打码密钥）
   └─ notifier.py    Telegram / Webhook 成交通知
        │
 界面与日常任务
   ├─ dashboard/     FastAPI + 网页（深色主题、中文）
   └─ daily/         每日一键流程 + 报告 + 可选本地定时器
```

## 2. signals.json 接口

- 第一阶段的字段（`generated_at, source, data_note, strategy, latest, backtest, signals`）**保持不变**，按主资产计算。
- 新增可选字段：`schema_version: 2`、`primary_asset`、`assets{资产: {action, score, label, close, atr, rsi, macd_hist, mtf_bias, synthetic, source, votes…}}`、`data_sources`。
- 执行层只读 `assets`；旧程序读旧字段，不受影响。

## 3. 三种执行模式

| 模式 | 行为 |
|---|---|
| **手动 manual**（默认） | 只显示信号和建议数量，不下单；你在网页里可以记录自己做的交易 |
| **半自动 semi_auto** | 信号通过风控后进入「待确认订单」，在网页里一键确认/拒绝；确认时会**再做一次风控检查** |
| **全自动 auto** | `python -m execution.autotrader --broker paper`（或 `./run_paper_loop.sh`）每 15 分钟抓取最新公开行情、重算信号并在模拟账户执行；与每日任务共用状态，同一根 K 线的同一信号只会处理一次；23:00 日报包含当天循环里的成交 |

券商默认 **paper（本地模拟成交）**。切换到 `ccxt` 时默认是交易所**测试网/沙盒**。

## 4. 风控（config/execution.yaml，每笔下单前执行）

- **定仓**：ATR 法（每笔风险 = 净值 × 1%，止损 2×ATR）或固定比例；单资产上限 25%。
- **止损 / 止盈**：每笔开仓自动设置；每次运行用最近 24h 高低价检查是否触发。
- **日亏损上限**：净值较当日开始下跌 3% → 当天不再开新仓。
- **回撤熔断**：净值较峰值回撤 15% → 停止开仓，直到手动复位（网页按钮或 `python -m execution.cli reset-breaker`）。
- **每日最多下单数**：10。
- **Kill switch**：项目根目录存在 `KILL_SWITCH` 文件，或网页/CLI 开启 → 不发任何订单（包括平仓）。
- **成本过滤**：预期优势 < 1.5 × 预估往返成本时拒绝开仓。
- 所有盈亏判断都用**净值**（扣除手续费、价差、冲击、资金费之后）。
- 平仓（降低风险）不受日亏损/熔断限制，只受 kill switch 限制。
- 每个决策（看到信号、风控结果、下单、拒绝、成交、暂停）都写入 `logs/decisions.jsonl` 并在网页显示。

## 5. 高保真模拟（execution/costs.py）

- **手续费**：config/fees.yaml，按交易所和现货/永续区分 maker/taker；市价单=taker，限价单=maker。
- **价差 + 冲击**：真实加密资产在成交时抓取实时盘口，逐档计算 VWAP；没有盘口时用 ATR 推算价差 + 平方根冲击模型。每笔成交记录使用的模型。
- **部分成交**：受盘口深度和「平均K线成交量 × 10%」限制；未成交部分按配置取消或顺延（平仓总是顺延）；记录成交率。
- **资金费**：永续合约每 8 小时（00/08/16 UTC）结算一次，优先用实时费率，取不到用默认值。默认交易现货。
- **毛利 vs 净利**：每笔成交都按「参考中间价」拆分成本，保证 **毛利 − 成本 = 净利** 精确成立（测试覆盖）。

## 6. 数据模型

| 模型 | 主要字段 |
|---|---|
| Price bar | date, open, high, low, close, volume |
| Signal | asset, timeframe, action, score, label, votes[], close, atr, rsi, macd_hist, mtf_bias, synthetic |
| Order | id, asset, side, qty, order_type, status (pending/confirmed/submitted/filled/partially_filled/carried/rejected/canceled), mode, reason |
| Fill | order_id, qty, fill_ratio, mid, price, fee, spread_cost, impact_cost, model |
| Position | asset, qty, entry_mid, entry_cash, entry_fee/spread/impact, funding_paid, stop, take_profit |
| Trade | entry/exit mid & price, gross, fees, spread, impact, funding, net |

## 7. 文件结构

```
trading-system/
  PLAN.md  README.md  requirements.txt  pytest.ini  run_daily.sh  .env.example  .gitignore
  config/execution.yaml  config/fees.yaml
  analysis/  indicators.py signals.py backtest.py io.py run.py   ← 第一阶段
             data.py mtf.py summary.py strategies.py engine.py feed.py plots.py sample_data.py
  execution/ engine.py risk.py costs.py state.py logger.py notifier.py env.py providers.py runtime.py
             autotrader.py cli.py brokers/{base,paper,ccxt_broker,alpaca_stub}.py
  daily/     run.py report.py scheduler.py
  dashboard/ app.py static/{index.html,app.js,style.css}
  data/      sample_prices.csv  stocks/SYN-*.csv  crypto/{BINANCE-*,OKX-*,SYN-*}_1h.csv  CSV_FORMAT.md
  output/    signals.json signals.csv backtest_results.* chart*.png
  reports/   daily_summary.md summary_log.md
  state/     paper.sqlite        logs/ decisions.jsonl
  tests/     62 个 pytest 测试
```

## 8. 路线

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 基础分析模块（SMA+RSI 信号、回测、CLI） | ✅ 完成 |
| 2 | 全指标分析、多周期、多资产数据、回测引擎、仪表盘 | ✅ 完成 |
| 3 | 执行模块（三模式、风控、Paper/CCXT、通知、日志） | ✅ 完成 |
| 4 | 每日模拟流程、高保真成本模型、日报 | ✅ 完成 |
| 5 | 真实股票数据接入（你提供 CSV 或数据源密钥）、更多策略、参数优化与样本外验证 | 待做 |
| 6 | Alpaca 模拟盘适配器实现；交易所测试网实测（需要你的测试网密钥） | 待做 |

## 9. 能做 / 不能做 / 安全说明

**能做**：用公开行情（无需密钥）分析加密货币；用你提供的 CSV 分析股票；回测；在本地模拟账户里按真实盘口和费率模拟执行；每天自动生成报告。

**需要你提供的**：
- 真实股票数据（CSV 导出或数据源）——现在股票全是**合成数据**。
- 交易所**测试网**密钥（用 CCXT 测试下单）；Telegram bot token / chat_id 或 Webhook URL（通知）。都放在本地 `.env`，不会写进日志，只发给对应服务的官方接口。

**不会做 / 做不到**：
- 不会在没有你明确配置的情况下动用真钱。真钱交易需要同时满足：`ccxt.live_trading: true`、`ccxt.live_confirm` 填写确认短语、环境变量 `CONFIRM_LIVE_TRADING=yes`。
- 没有历史盘口深度，不模拟延迟、排队位置、交易所故障；回测和模拟都可能明显好于实盘。

**⚠️ 真钱自动交易的风险**：程序错误、数据错误、网络中断、交易所异常、极端行情都可能造成快速、超出预期的亏损；止损不保证按止损价成交。建议长期只用模拟盘或测试网，并保持 kill switch 随手可用。

**本系统的任何信号、评分、回测和模拟结果都不是投资建议，盈亏由你自己判断和承担。**
