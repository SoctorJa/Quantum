"""Optional local scheduler: run `daily.run` once a day at a local time.

    venv/bin/python -m daily.scheduler --at 23:00

Keeps running in the foreground (use cron / Task Scheduler instead if you
prefer; see README). Uses the machine's local time zone."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import datetime, timedelta

from execution.runtime import ROOT


def next_run(at: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    hh, mm = (int(x) for x in at.split(":"))
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--at", default="23:00", help="local time HH:MM")
    a = p.parse_args(argv)
    while True:
        t = next_run(a.at)
        print(f"next daily run at {t:%Y-%m-%d %H:%M} (local)", flush=True)
        try:
            time.sleep(max(0.0, (t - datetime.now()).total_seconds()))
        except KeyboardInterrupt:
            return 0
        rc = subprocess.call([sys.executable, "-m", "daily.run"], cwd=str(ROOT))
        print(f"daily.run exit code {rc}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
