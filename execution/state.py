"""Persistent paper-account state in SQLite: cash, positions, orders, fills,
round-trip trades, equity history, cost ledger, halts and settings."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from typing import Any

from execution.logger import now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS positions (
  asset TEXT PRIMARY KEY, kind TEXT, venue TEXT, instrument TEXT, qty REAL,
  entry_mid REAL, entry_cash REAL, entry_fee REAL, entry_spread REAL, entry_impact REAL,
  funding_paid REAL DEFAULT 0, stop REAL, take_profit REAL, opened_at TEXT,
  last_funding_ts TEXT, last_mark REAL, synthetic INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, asset TEXT, side TEXT, qty REAL,
  order_type TEXT, limit_price REAL, status TEXT, mode TEXT, reason TEXT, meta TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS fills (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, order_id INTEGER, asset TEXT, side TEXT,
  requested_qty REAL, qty REAL, fill_ratio REAL, mid REAL, price REAL, fee REAL, spread_cost REAL,
  impact_cost REAL, liquidity TEXT, model TEXT, mode TEXT, broker TEXT, reason TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT, asset TEXT, opened_at TEXT, closed_at TEXT, day TEXT, qty REAL,
  entry_mid REAL, exit_mid REAL, entry_price REAL, exit_price REAL, gross REAL, fees REAL, spread REAL,
  impact REAL, funding REAL, net REAL, exit_reason TEXT);
CREATE TABLE IF NOT EXISTS equity (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, equity REAL, cash REAL, positions_value REAL);
CREATE TABLE IF NOT EXISTS costs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, asset TEXT, kind TEXT, amount REAL, ref TEXT);
CREATE TABLE IF NOT EXISTS halts (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, kind TEXT, reason TEXT, active INTEGER, reset_at TEXT);
CREATE TABLE IF NOT EXISTS signal_actions (
  asset TEXT NOT NULL,
  bar_ts TEXT NOT NULL,
  action TEXT NOT NULL,
  acted_at TEXT,
  result TEXT,
  close REAL,
  source TEXT,
  PRIMARY KEY (asset, bar_ts, action));
"""


def today() -> str:
    return date.today().isoformat()  # box clock is in the user's zone (Europe/Rome)


class State:
    def __init__(self, path: str | Path, initial_cash: float = 100_000.0):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if self.get("cash") is None:
            self.set("cash", initial_cash)
            self.set("initial_cash", initial_cash)
            self.set("peak_equity", initial_cash)
            self.set("created_at", now_iso())
        self.db.commit()

    # -- key/value -------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set(self, key: str, value: Any) -> None:
        self.db.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, json.dumps(value)))
        self.db.commit()

    @property
    def cash(self) -> float:
        return float(self.get("cash", 0.0))

    def add_cash(self, delta: float) -> None:
        self.set("cash", self.cash + delta)

    # -- generic helpers -------------------------------------------------
    def rows(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def insert(self, table: str, rec: dict[str, Any]) -> int:
        cols = ",".join(rec)
        cur = self.db.execute(f"INSERT INTO {table}({cols}) VALUES({','.join('?' * len(rec))})", tuple(rec.values()))
        self.db.commit()
        return int(cur.lastrowid)

    def update(self, table: str, key: str, key_val: Any, rec: dict[str, Any]) -> None:
        sets = ",".join(f"{k}=?" for k in rec)
        self.db.execute(f"UPDATE {table} SET {sets} WHERE {key}=?", (*rec.values(), key_val))
        self.db.commit()

    # -- positions -------------------------------------------------------
    def positions(self) -> list[dict[str, Any]]:
        return self.rows("SELECT * FROM positions WHERE qty > 1e-12 ORDER BY asset")

    def position(self, asset: str) -> dict[str, Any] | None:
        r = self.rows("SELECT * FROM positions WHERE asset=? AND qty > 1e-12", (asset,))
        return r[0] if r else None

    def upsert_position(self, rec: dict[str, Any]) -> None:
        self.db.execute("DELETE FROM positions WHERE asset=?", (rec["asset"],))
        self.insert("positions", rec)

    def delete_position(self, asset: str) -> None:
        self.db.execute("DELETE FROM positions WHERE asset=?", (asset,))
        self.db.commit()

    # -- costs / equity --------------------------------------------------
    def add_cost(self, asset: str, kind: str, amount: float, ref: str = "") -> None:
        if amount:
            self.insert("costs", {"ts": now_iso(), "day": today(), "asset": asset, "kind": kind, "amount": amount, "ref": ref})

    def record_equity(self, equity: float, cash: float, positions_value: float) -> None:
        self.insert("equity", {"ts": now_iso(), "day": today(), "equity": equity, "cash": cash, "positions_value": positions_value})
        if equity > float(self.get("peak_equity", equity)):
            self.set("peak_equity", equity)

    def day_start_equity(self, day: str | None = None) -> float:
        """Last equity recorded before `day`, else the first record of `day`, else initial cash."""
        day = day or today()
        r = self.rows("SELECT equity FROM equity WHERE day < ? ORDER BY id DESC LIMIT 1", (day,))
        if r:
            return float(r[0]["equity"])
        r = self.rows("SELECT equity FROM equity WHERE day = ? ORDER BY id ASC LIMIT 1", (day,))
        return float(r[0]["equity"]) if r else float(self.get("initial_cash"))

    def orders_today(self, day: str | None = None) -> int:
        r = self.rows("SELECT COUNT(*) AS n FROM orders WHERE day=? AND status IN ('filled','partially_filled','submitted','confirmed')",
                      (day or today(),))
        return int(r[0]["n"])

    # -- halts -----------------------------------------------------------
    def active_halts(self, day: str | None = None) -> list[dict[str, Any]]:
        day = day or today()
        return self.rows("SELECT * FROM halts WHERE active=1 AND (kind='drawdown' OR day=?) ORDER BY id", (day,))

    def add_halt(self, kind: str, reason: str) -> dict[str, Any] | None:
        existing = [h for h in self.active_halts() if h["kind"] == kind]
        if existing:
            return None
        rec = {"ts": now_iso(), "day": today(), "kind": kind, "reason": reason, "active": 1, "reset_at": None}
        rec["id"] = self.insert("halts", rec)
        return rec

    def reset_halts(self, kind: str = "drawdown") -> int:
        cur = self.db.execute("UPDATE halts SET active=0, reset_at=? WHERE active=1 AND kind=?", (now_iso(), kind))
        if kind == "drawdown":
            # restart the drawdown clock from current equity
            last = self.rows("SELECT equity FROM equity ORDER BY id DESC LIMIT 1")
            if last:
                self.set("peak_equity", float(last[0]["equity"]))
        self.db.commit()
        return cur.rowcount

    # -- signal dedupe (per asset + signal-bar timestamp + action) --------
    def already_acted(self, asset: str, bar_ts: str, action: str) -> dict[str, Any] | None:
        """Return the prior decision for this (asset, bar, action), if any."""
        if not asset or not bar_ts or not action:
            return None
        rows = self.rows(
            "SELECT * FROM signal_actions WHERE asset=? AND bar_ts=? AND action=?",
            (asset, str(bar_ts), action.upper()),
        )
        return rows[0] if rows else None

    def record_signal_action(self, asset: str, bar_ts: str, action: str, result: str,
                             close: float | None = None, source: str | None = None) -> None:
        """Remember that this signal bar was already handled. Idempotent."""
        if not asset or not bar_ts or not action:
            return
        self.db.execute(
            "INSERT INTO signal_actions(asset, bar_ts, action, acted_at, result, close, source) "
            "VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(asset, bar_ts, action) DO NOTHING",
            (asset, str(bar_ts), action.upper(), now_iso(), result, close, source),
        )
        self.db.commit()
