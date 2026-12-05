#!/bin/bash
# Keeps the paper auto-trader running; restarts on exit. Paper broker only.
# Each cycle (15 min): fetch live CCXT data, recompute signals, run paper decisions.
cd "$(dirname "$0")"
mkdir -p logs
while true; do
  echo "[$(date '+%F %T')] start paper autotrader" >> logs/paper_loop.log
  CONFIRM_LIVE_TRADING=no venv/bin/python -m execution.autotrader --mode auto --broker paper --interval 900 >> logs/paper_loop.log 2>&1
  echo "[$(date '+%F %T')] exited code $?, restarting in 30s" >> logs/paper_loop.log
  sleep 30
done
