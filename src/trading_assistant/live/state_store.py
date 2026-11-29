"""SQLite persistence for the paper account: survives crashes and restarts."""
from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, signal_time TEXT NOT NULL,
  entry_time TEXT NOT NULL, score REAL, ref_price REAL, stop REAL, target REAL,
  status TEXT NOT NULL, detail TEXT, payload TEXT, UNIQUE(symbol, signal_time));
CREATE TABLE IF NOT EXISTS positions (
  id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, entry_time TEXT, exit_time TEXT,
  qty INTEGER, entry_fill REAL, exit_fill REAL, net_pnl REAL, net_r REAL, exit_reason TEXT,
  signal_price REAL, slippage_vs_signal_bps REAL);
"""


class StateStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # key/value ---------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._db.execute("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             (key, json.dumps(value)))
            self._db.commit()

    # signals -----------------------------------------------------------
    def record_signal(self, *, symbol: str, signal_time: str, entry_time: str, score: float,
                      ref_price: float, stop: float, target: float, status: str, detail: str = "",
                      payload: Mapping[str, Any] | None = None) -> bool:
        """Insert once per (symbol, signal_time). Returns False if it already existed."""
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO signals(symbol,signal_time,entry_time,score,ref_price,stop,target,status,detail,payload)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (symbol, signal_time, entry_time, score, ref_price, stop, target, status, detail,
                 json.dumps(payload or {})))
            self._db.commit()
            return cur.rowcount == 1

    def update_signal_status(self, symbol: str, signal_time: str, status: str, detail: str = "") -> None:
        with self._lock:
            self._db.execute("UPDATE signals SET status=?, detail=? WHERE symbol=? AND signal_time=?",
                             (status, detail, symbol, signal_time))
            self._db.commit()

    def signals(self) -> list[dict]:
        with self._lock:
            cur = self._db.execute("SELECT symbol,signal_time,entry_time,score,ref_price,stop,target,status,detail FROM signals ORDER BY id")
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    # position ----------------------------------------------------------
    def save_position(self, payload: Mapping[str, Any] | None) -> None:
        with self._lock:
            if payload is None:
                self._db.execute("DELETE FROM positions")
            else:
                self._db.execute("INSERT INTO positions(id,payload) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                                 (json.dumps(payload),))
            self._db.commit()

    def load_position(self) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT payload FROM positions WHERE id=1").fetchone()
        return json.loads(row[0]) if row else None

    # trades ------------------------------------------------------------
    def add_trade(self, **t: Any) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO trades(symbol,entry_time,exit_time,qty,entry_fill,exit_fill,net_pnl,net_r,exit_reason,signal_price,slippage_vs_signal_bps)"
                " VALUES(:symbol,:entry_time,:exit_time,:qty,:entry_fill,:exit_fill,:net_pnl,:net_r,:exit_reason,:signal_price,:slippage_vs_signal_bps)", t)
            self._db.commit()

    def trades(self) -> list[dict]:
        with self._lock:
            cur = self._db.execute("SELECT symbol,entry_time,exit_time,qty,entry_fill,exit_fill,net_pnl,net_r,exit_reason,signal_price,slippage_vs_signal_bps FROM trades ORDER BY id")
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
