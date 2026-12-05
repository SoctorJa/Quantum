# 价格 CSV 格式

分析模块读取的是普通 CSV。以 `#` 开头的行会当作注释忽略。

## 推荐列（本项目自带样本就是这个格式）

```
date,open,high,low,close,volume
2024-01-02,100.12,101.40,99.80,100.55,1234567
```

- `date`：日期，推荐 `YYYY-MM-DD`。也接受常见可解析格式。
- `open` / `high` / `low` / `close`：数字。
- `volume`：成交量，整数或小数都可以。

列名大小写不敏感。同一天出现多行时，保留最后一行，并按日期升序排列。

## 用你自己的真实数据替换样本

`data/sample_prices.csv` **是合成数据**（固定种子的随机游走），只用来演示和测试，不是真实行情。

你可以把导出的 CSV 另存到任意路径，然后：

```bash
python -m analysis.run /path/to/your.csv
```

也接受只有 `date,close` 的文件：缺少的 open/high/low 会用 close 填上，volume 记为 0。回测在没有 open 时会改用当日收盘价成交。

## Yahoo Finance 导出

Yahoo 下载的列一般是：

`Date,Open,High,Low,Close,Adj Close,Volume`

可以直接用。模块会识别这些列名。策略默认使用 `Close`（Yahoo 的 Close 通常已经做了拆股复权）。

## 交易所或券商导出

只要包含日期和收盘价即可。若列名不同，用 Excel / Numbers 把表头改成上面的推荐名再保存为 CSV。
