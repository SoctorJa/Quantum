# 仪表盘如何在浏览器里打开

本地完整功能（含模拟账户下单、确认、Kill switch）请在自己的电脑运行：

```bash
venv/bin/python -m dashboard.app
# 打开 http://127.0.0.1:8000
```

这需要一台一直开着的 Python 进程，并且默认只监听本机，不适合直接当成公网站点。

## 选择：静态导出 + GitHub Pages（本仓库采用）

| 方案 | 优点 | 缺点 |
|---|---|---|
| **静态 HTML + JSON 快照，GitHub Pages** | 仓库建好后只需在仓库设置里打开 Pages，不必再注册 Vercel / Railway；可用 Actions 定时用公开行情刷新；免费 | 页面是快照，不能在网页里真实/模拟下单；定时任务偶尔会延迟 |
| Vercel 等 Python 无服务器 | 可保留部分 API | 需要你用 GitHub 登录 Vercel 并授权；长时间运行的循环不适合无服务器 |
| 免费后端主机（Railway / Render / Fly） | 可 24 小时跑 FastAPI | 要另开账号，可能休眠或产生费用，还要自己管密钥和端口 |

因此选择 **GitHub Pages 静态站点**：分析图、综合信号、相关性和回测表都可以看；交易执行只在本地仪表盘里进行。

仓库推送后请打开 GitHub：**Settings → Pages → Build and deployment → Source: GitHub Actions**。工作流是 `.github/workflows/pages.yml`，在推送到 `main` 时、以及每 30 分钟（公开行情）运行一次 `scripts/export_static.py --fetch`，再发布 `site/`。也可在 Actions 里手动 Run workflow。

站点地址（用户名按小写）：`https://soctorja.github.io/quant-trading/`

## 关于行情源

GitHub Actions 的托管 runner 多在美国。Binance 的公开 REST 接口经常从这类机房被拦截。导出脚本会按 **OKX → Kraken → Bybit → Binance** 的顺序尝试，成功则写入快照并标注实际来源。若全部失败，则使用仓库里已缓存的 CSV 或合成数据，并在页面上标明。

## 本地生成快照

```bash
venv/bin/python scripts/export_static.py --out site --fetch
venv/bin/python -m http.server 8080 --directory site
```

不要把 `.env` 或 `state/*.sqlite` 上传到 Pages。导出脚本只写公开的行情与指标 JSON，不会读取或写入 API 密钥。
