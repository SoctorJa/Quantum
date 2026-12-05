"""Execution control CLI.

    python -m execution.cli status
    python -m execution.cli set-mode manual|semi_auto|auto
    python -m execution.cli kill on|off
    python -m execution.cli reset-breaker
    python -m execution.cli pending
    python -m execution.cli confirm <id> | reject <id>
"""

from __future__ import annotations

import argparse
import json

from execution.engine import MODES, load_signals
from execution.runtime import ROOT, build_engine, load_config


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    m = sub.add_parser("set-mode"); m.add_argument("mode", choices=MODES)
    k = sub.add_parser("kill"); k.add_argument("state", choices=["on", "off"])
    sub.add_parser("reset-breaker")
    sub.add_parser("pending")
    c = sub.add_parser("confirm"); c.add_argument("id", type=int)
    r = sub.add_parser("reject"); r.add_argument("id", type=int)
    a = p.parse_args(argv)
    cfg = load_config()
    eng = build_engine(cfg, live_data=a.cmd == "confirm")
    sig = ROOT / cfg.get("signals_path", "output/signals.json")
    payload = load_signals(sig) if sig.exists() else {}
    if a.cmd == "status":
        eq, pv = eng.equity(eng.contexts(payload))
        print(json.dumps({"mode": eng.mode, "broker": eng.broker.name, "cash": eng.state.cash, "equity": eq,
                          "positions": eng.state.positions(), "risk": eng.risk.status(eq)}, ensure_ascii=False, indent=2, default=str))
    elif a.cmd == "set-mode":
        eng.state.set("mode", a.mode); eng.log.write("mode_changed", mode=a.mode, by="cli"); print("mode =", a.mode)
    elif a.cmd == "kill":
        path = eng.risk.kill_switch_path
        if a.state == "on":
            path.write_text("kill switch on\n"); eng.state.set("kill_switch", True)
        else:
            path.unlink(missing_ok=True); eng.state.set("kill_switch", False)
        eng.log.write("kill_switch", state=a.state, by="cli"); print("kill switch", a.state)
    elif a.cmd == "reset-breaker":
        n = eng.state.reset_halts("drawdown"); eng.log.write("breaker_reset", count=n, by="cli"); print("reset", n)
    elif a.cmd == "pending":
        print(json.dumps(eng.pending_orders(), ensure_ascii=False, indent=2, default=str))
    elif a.cmd == "confirm":
        print(json.dumps(eng.confirm(a.id, payload), ensure_ascii=False, indent=2, default=str))
    elif a.cmd == "reject":
        print(json.dumps(eng.reject(a.id), ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
