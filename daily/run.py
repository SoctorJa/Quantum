"""Daily simulation pipeline (non-interactive; exit 0 on success).

    cd /workspace/trading-system && venv/bin/python -m daily.run

Steps: fetch data (CCXT public for crypto, CSV for stocks; fallback to cache,
then synthetic with a clear label) -> analysis -> output/signals.json ->
one AUTO pass on the PAPER broker (state persisted in state/paper.sqlite,
shared with the 15-minute loop; signal-bar dedupe prevents double trades) ->
reports/daily_summary.md + append to reports/summary_log.md.

The report includes any paper trades the loop already made earlier today.
"""

from __future__ import annotations

import argparse
import sys
import traceback
from datetime import datetime

from daily.cycle import gather, refresh_and_trade, write_json_atomic  # re-exported
from daily.report import build_summary
from execution.logger import now_iso
from execution.runtime import ROOT, build_engine, load_config

__all__ = ["gather", "write_json_atomic", "main"]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Daily paper-trading simulation")
    p.add_argument("--no-fetch", action="store_true", help="skip live CCXT fetch (use cache/synthetic)")
    p.add_argument("--no-live-book", action="store_true", help="don't fetch live order books/funding")
    a = p.parse_args(argv)
    started = datetime.now()
    cfg = load_config()
    reports = ROOT / "reports"
    reports.mkdir(exist_ok=True)
    try:
        eng = build_engine(cfg, mode="auto", broker="paper", live_data=not a.no_live_book)
        payload, sources, run = refresh_and_trade(
            eng, cfg, fetch=not a.no_fetch, source_label="daily.run", root=ROOT
        )
        md = build_summary(eng, payload, run, sources, started)
        (reports / "daily_summary.md").write_text(md + "\n", encoding="utf-8")
        log_path = reports / "summary_log.md"
        header = "" if log_path.exists() else "# 每日模拟交易 · 累计日志\n\n"
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(header + "\n---\n\n" + md.replace("# 每日模拟交易报告", "## 每日模拟交易报告", 1)
                     .replace("\n## ", "\n### ").replace("### 每日模拟交易报告", "## 每日模拟交易报告") + "\n")
        print(f"daily.run OK  equity={run['equity']:.2f}  fills={len(run['fills'])}  "
              f"rejections={len(run['rejections'])}  deduped={len(run.get('deduped') or [])}  "
              f"-> {reports / 'daily_summary.md'}")
        return 0
    except Exception as err:
        msg = f"daily.run FAILED at {now_iso()}: {type(err).__name__}: {err}"
        print(msg, file=sys.stderr)
        traceback.print_exc()
        with (reports / "summary_log.md").open("a", encoding="utf-8") as fh:
            fh.write(f"\n---\n\n## {started:%Y-%m-%d} 运行失败\n\n```\n{msg}\n```\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
