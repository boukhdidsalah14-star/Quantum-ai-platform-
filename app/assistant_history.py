"""Durable per-customer Quantum Core conversation history."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from app.database import sqlite3


def _connect():
    path = Path(os.getenv("QUANTUM_DB_PATH", "data/quantum_ai.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def init_db() -> None:
    with _connect() as db:
        db.execute("""
        CREATE TABLE IF NOT EXISTS assistant_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id TEXT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            role TEXT NOT NULL CHECK(role IN ('user','assistant')),
            content TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_assistant_messages_customer ON assistant_messages(customer_id,id)")


def get_history(customer_id: str, limit: int = 40) -> list[dict]:
    init_db()
    with _connect() as db:
        rows = db.execute("""
            SELECT role, content, created_at FROM (
                SELECT id, role, content, created_at
                FROM assistant_messages WHERE customer_id=?
                ORDER BY id DESC LIMIT ?
            ) recent ORDER BY id ASC
        """, (customer_id, max(1, min(100, int(limit))))).fetchall()
    return [{"role": row["role"], "content": row["content"], "created_at": int(row["created_at"])} for row in rows]


def append_exchange(customer_id: str, user_message: str, assistant_message: str) -> None:
    now = int(time.time())
    with _connect() as db:
        db.execute("INSERT INTO assistant_messages(customer_id,role,content,created_at) VALUES(?,?,?,?)",
                   (customer_id, "user", user_message[:2000], now))
        db.execute("INSERT INTO assistant_messages(customer_id,role,content,created_at) VALUES(?,?,?,?)",
                   (customer_id, "assistant", assistant_message[:8000], now))
        db.execute("""
            DELETE FROM assistant_messages
            WHERE customer_id=? AND id NOT IN (
                SELECT id FROM assistant_messages WHERE customer_id=? ORDER BY id DESC LIMIT 100
            )
        """, (customer_id, customer_id))


def clear_history(customer_id: str) -> None:
    with _connect() as db:
        db.execute("DELETE FROM assistant_messages WHERE customer_id=?", (customer_id,))
