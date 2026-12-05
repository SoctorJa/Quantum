# 个人量化分析与模拟交易系统

这是一个**在你自己电脑上运行的个人工具**：分析股票（CSV）和加密货币（公开行情），计算技术指标和综合信号，做多策略回测，并在**本地模拟账户**里按规则记账。

它**不是交易所**，不会撮合他人订单，也不会托管资金。默认只用模拟资金，**不会向任何券商下真实订单**。本仓库和所有输出都**不是投资建议**。

在线演示（静态快照，只读，由 GitHub Actions 定时用公开行情刷新）发布后地址为：

`https://soctorja.github.io/quant-trading/`

（仓库创建并启用 GitHub Pages 之后才会生效。）

本地图表示例：

![BTC/USDT 4 小时图表示例](docs/samples/chart-btc-usdt-4h.png)

## 环境要求

- Python **3.10** 或更高（开发时在 3.13 上测试通过）
- 能访问互联网（抓取加密货币公开行情、以及仪表盘加载图表库 CDN）
- 不需要交易所 API 密钥即可做分析和纸上模拟

```bash
git clone https://github.com/SoctorJa/quant-trading.git
cd quant-trading
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # 可选：通知或测试网密钥，留空即可
```

## 本地运行纸上模拟

所有脚本默认使用 **PaperBroker（本地模拟成交）**。请始终在项目目录下、用项目自带的虚拟环境运行。

**1. 连续模拟（推荐）：每 15 分钟拉一次行情并决策**

```bash
./run_paper_loop.sh
```

等价于：

```bash
CONFIRM_LIVE_TRADING=no venv/bin/python -m execution.autotrader --mode auto --broker paper --interval 900
```

**2. 每天一次完整报告（建议自己用 cron / 计划任务设在 23:00 本地时间）**

```bash
./run_daily.sh
# 或：venv/bin/python -m daily.run
```

报告写到 `reports/daily_summary.md`，并追加到 `reports/summary_log.md`。会包含当天 15 分钟循环里已经记下的模拟成交。

**3. 本地仪表盘（可交互，含模拟账户）**

```bash
venv/bin/python -m dashboard.app
```

然后在浏览器打开 http://127.0.0.1:8000 （默认只监听本机）。可切换资产和周期、看图、看综合信号、跑回测，也可以在「交易执行」里切换手动 / 半自动 / 全自动（只作用于本地模拟账户）。

## 资金始终是模拟的

配置里 `config/execution.yaml` 的 `live_trading` **必须保持 `false`**（本仓库已是如此）。循环脚本也会把 `CONFIRM_LIVE_TRADING` 设为 `no`。

若有人想对接触交易所（例如测试网），需要**同时**满足下面三项，缺一不可；**强烈不建议**打开真钱自动交易：

1. `config/execution.yaml` 里 `ccxt.live_trading: true`
2. 同一段配置里 `ccxt.live_confirm` 填写短语 `I_UNDERSTAND_THIS_USES_REAL_MONEY`
3. 环境变量 `CONFIRM_LIVE_TRADING=yes`

即便如此，仍可能因程序错误、数据中断、滑点或极端行情造成超出预期的亏损。日常请只用模拟盘或交易所测试网，并保留 `KILL_SWITCH` 文件和仪表盘上的紧急停止开关。

## 15 分钟流程和每日报告

`./run_paper_loop.sh` 每次循环会：

1. 用 CCXT **公开接口**（无需密钥）抓取配置中的真实加密货币 K 线（默认 BTC / ETH / SOL）；失败则用本地缓存，再不行才回退到带「合成」标记的演示数据。
2. 重新计算指标与综合信号，写入 `output/signals.json`（第一阶段的字段保持兼容，只新增可选字段）。
3. 在本地模拟账户上做一次决策：按盘口或模型计入手续费、价差和冲击，并执行全部风控（定仓、止损/止盈、日亏损上限、回撤熔断、每日单数、成本过滤、Kill switch）。
4. 把每一步记入 `logs/decisions.jsonl`。

去重：状态库 `state/paper.sqlite` 的 `signal_actions` 表按「资产 + K 线时间 + 买/卖方向」记一笔。同一根未收盘的 K 线不会被重复下单；23:00 的每日任务和 15 分钟循环共用这个状态，也不会对同一根信号交易两次。方向如果在同一根 K 线上翻转（例如先买后卖），仍允许处理新方向。

股票目前仓库里是 `SYN-*` **合成数据**，默认不参与模拟交易。把真实 CSV 放到 `data/stocks/` 并写入 `config/execution.yaml` 的 `universe` 后即可分析。

## 测试

```bash
pytest
```

应看到全部测试通过（当前为 71 项）。测试使用伪造密钥字符串验证「密钥不会写入日志」，那些字符串不是真实密钥。

## 把仪表盘放到浏览器里给别人看

本地 `dashboard.app` 需要一直开着 Python 服务，不适合直接放到公网。本仓库选择最简单、**无需再注册 Vercel 等账号**的方式：把图表和信号导出成静态网页，用 **GitHub Pages** 发布。步骤和设计说明见 [docs/DASHBOARD.md](docs/DASHBOARD.md)。

在仓库根目录预览：

```bash
venv/bin/python scripts/export_static.py --out site --fetch
venv/bin/python -m http.server 8080 --directory site
```

然后打开 http://127.0.0.1:8080 。静态站点是只读快照，不包含模拟下单按钮。

## 免责声明

本项目仅供学习、研究和个人模拟。任何指标、评分、回测和模拟成交都**不是投资建议**，也不保证未来收益。使用本工具产生的任何盈亏，由你自己判断和承担。
