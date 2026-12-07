"""SQLite storage for users, login tokens and orders.

Every order function takes the owner's user id and filters on it, so one user can never read,
change or delete another user's order. All SQL is parameterized.
"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from app import config
from app.schemas import FIELDS, Order, OrderFields

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id                 INTEGER PRIMARY KEY,
    user_id            INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    patient_first_name TEXT,
    patient_last_name  TEXT,
    patient_dob        TEXT,
    provider_name      TEXT,
    provider_npi       TEXT,
    status             TEXT NOT NULL CHECK (status IN ('verified', 'needs_review')),
    review_reasons     TEXT NOT NULL DEFAULT '[]',
    source             TEXT NOT NULL CHECK (source IN ('upload', 'manual')),
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS orders_by_user ON orders (user_id, id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def session(path: str | None = None):
    """Open a connection, commit if the block succeeds, and always close it."""
    conn = sqlite3.connect(path or config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init(path: str | None = None) -> None:
    """Create the tables if they do not exist. Safe to run on every start."""
    with session(path) as conn:
        conn.executescript(SCHEMA)


# ---- users and tokens --------------------------------------------------------------

def create_user(conn, username: str, password_hash: str) -> int | None:
    """Add a user and return the id, or None if the username is taken."""
    try:
        cur = conn.execute("INSERT INTO users (username, password_hash, created_at) "
                           "VALUES (?, ?, ?)", (username, password_hash, now()))
    except sqlite3.IntegrityError:
        return None
    return cur.lastrowid


def find_user(conn, username: str) -> sqlite3.Row | None:
    return conn.execute("SELECT id, password_hash FROM users WHERE username = ?",
                        (username,)).fetchone()


def save_token(conn, token_hash: str, user_id: int, expires_at: str) -> None:
    conn.execute("INSERT INTO tokens (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                 (token_hash, user_id, expires_at))


def user_for_token(conn, token_hash: str) -> int | None:
    """The user a token belongs to, if it exists and has not expired."""
    row = conn.execute("SELECT user_id FROM tokens WHERE token_hash = ? AND expires_at > ?",
                       (token_hash, now())).fetchone()
    return row["user_id"] if row else None


# ---- orders ------------------------------------------------------------------------------

def to_order(row: sqlite3.Row) -> Order:
    data = dict(row)
    data["review_reasons"] = json.loads(data["review_reasons"])
    data.pop("user_id")
    return Order(**data)


# Column names below come from FIELDS, a fixed list in code; every value goes in as a parameter.
def insert_order(conn, user_id: int, fields: OrderFields, status: str, reasons: list[str],
                 source: str) -> int:
    values = fields.model_dump()
    stamp = now()
    cur = conn.execute(
        f"INSERT INTO orders (user_id, {', '.join(FIELDS)}, status, review_reasons, source, "
        f"created_at, updated_at) VALUES (?, {', '.join('?' for _ in FIELDS)}, ?, ?, ?, ?, ?)",
        (user_id, *[values[f] for f in FIELDS], status, json.dumps(reasons), source, stamp, stamp))
    return cur.lastrowid


def get_order(conn, user_id: int, order_id: int) -> Order | None:
    row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?",
                       (order_id, user_id)).fetchone()
    return to_order(row) if row else None


def list_orders(conn, user_id: int, status: str | None = None, limit: int = 50,
                offset: int = 0) -> list[Order]:
    sql, args = "SELECT * FROM orders WHERE user_id = ?", [user_id]
    if status:
        sql += " AND status = ?"
        args.append(status)
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    return [to_order(r) for r in conn.execute(sql, (*args, limit, offset))]


def update_order(conn, user_id: int, order_id: int, fields: OrderFields, status: str,
                 reasons: list[str]) -> Order | None:
    values = fields.model_dump()
    cur = conn.execute(
        f"UPDATE orders SET {', '.join(f'{f} = ?' for f in FIELDS)}, status = ?, "
        f"review_reasons = ?, updated_at = ? WHERE id = ? AND user_id = ?",
        (*[values[f] for f in FIELDS], status, json.dumps(reasons), now(), order_id, user_id))
    return get_order(conn, user_id, order_id) if cur.rowcount else None


def delete_order(conn, user_id: int, order_id: int) -> bool:
    cur = conn.execute("DELETE FROM orders WHERE id = ? AND user_id = ?", (order_id, user_id))
    return cur.rowcount == 1
