"""SQLite access layer. stdlib sqlite3 only, connection-per-request.

WAL is set once at init (persistent). synchronous/busy_timeout/foreign_keys
are per-connection and re-applied on every open.
"""

import json
import os
import sqlite3
import time
from datetime import datetime, timezone

from app import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    event_id          TEXT PRIMARY KEY,
    message_id        TEXT,
    webhook_id        TEXT,
    event_type        TEXT NOT NULL,
    device_id         TEXT NOT NULL,
    sender            TEXT,
    recipient         TEXT,
    sim_number        INTEGER,
    body              TEXT,
    received_at       TEXT,
    received_at_epoch INTEGER NOT NULL,
    stored_at         TEXT NOT NULL,
    raw_event_json    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS messages_received_at_idx
    ON messages(received_at_epoch DESC);

CREATE INDEX IF NOT EXISTS messages_sender_idx
    ON messages(sender);

CREATE TABLE IF NOT EXISTS device_state (
    device_id              TEXT PRIMARY KEY,
    last_seen_epoch        INTEGER NOT NULL,
    last_event_type        TEXT,
    last_ping_epoch        INTEGER,
    last_app_started_epoch INTEGER
);
"""


def connect(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or config.DB_PATH
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous = FULL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init(db_path: str | None = None) -> None:
    path = db_path or config.DB_PATH
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def _parse_received_at(payload: dict) -> tuple[str | None, int]:
    raw = payload.get("receivedAt")
    if raw:
        try:
            ts = raw.replace("Z", "+00:00")
            return raw, int(datetime.fromisoformat(ts).timestamp())
        except ValueError:
            pass
    return raw, int(time.time())


class DuplicateEvent(Exception):
    pass


def store_message(conn: sqlite3.Connection, event: dict, raw_body: bytes) -> None:
    """Insert an sms:received event. Raises DuplicateEvent on replay.

    Runs inside `with conn:` so the transaction commits before the caller
    builds the 204 response (SMSGate must only see 2xx after durability).
    """
    payload = event.get("payload") or {}
    received_at, received_at_epoch = _parse_received_at(payload)
    now = datetime.now(timezone.utc)
    try:
        with conn:
            conn.execute(
                """INSERT INTO messages (event_id, message_id, webhook_id,
                       event_type, device_id, sender, recipient, sim_number,
                       body, received_at, received_at_epoch, stored_at,
                       raw_event_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event["id"],
                    payload.get("messageId"),
                    event.get("webhookId"),
                    event["event"],
                    event["deviceId"],
                    payload.get("phoneNumber") or payload.get("sender"),
                    payload.get("recipient"),
                    payload.get("simNumber"),
                    payload.get("message"),
                    received_at,
                    received_at_epoch,
                    now.isoformat(),
                    raw_body.decode("utf-8", errors="replace"),
                ),
            )
            _touch_device(conn, event["deviceId"], event["event"], int(now.timestamp()))
    except sqlite3.IntegrityError as exc:
        raise DuplicateEvent(event["id"]) from exc


def record_device_event(conn: sqlite3.Connection, event: dict) -> None:
    """system:ping / app:started / unknown events: device_state only.

    Idempotent by construction, so replays are naturally 204-safe.
    """
    now_epoch = int(time.time())
    with conn:
        _touch_device(conn, event["deviceId"], event["event"], now_epoch)


def _touch_device(conn: sqlite3.Connection, device_id: str, event_type: str, now_epoch: int) -> None:
    conn.execute(
        """INSERT INTO device_state (device_id, last_seen_epoch, last_event_type,
               last_ping_epoch, last_app_started_epoch)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(device_id) DO UPDATE SET
               last_seen_epoch = excluded.last_seen_epoch,
               last_event_type = excluded.last_event_type,
               last_ping_epoch = COALESCE(excluded.last_ping_epoch, device_state.last_ping_epoch),
               last_app_started_epoch = COALESCE(excluded.last_app_started_epoch,
                                                 device_state.last_app_started_epoch)""",
        (
            device_id,
            now_epoch,
            event_type,
            now_epoch if event_type == "system:ping" else None,
            now_epoch if event_type == "app:started" else None,
        ),
    )


def query_messages(
    conn: sqlite3.Connection,
    q: str = "",
    sender: str = "",
    date_from: str = "",
    date_to: str = "",
    page: int = 1,
    page_size: int | None = None,
) -> tuple[list[sqlite3.Row], int]:
    """Newest-first message list with LIKE search + filters. Returns (rows, total)."""
    size = page_size or config.PAGE_SIZE
    where, params = ["event_type = 'sms:received'"], []
    if q:
        where.append("body LIKE ? ESCAPE '\\'")
        params.append("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if sender:
        where.append("sender LIKE ? ESCAPE '\\'")
        params.append("%" + sender.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if date_from:
        where.append("received_at_epoch >= ?")
        params.append(int(datetime.fromisoformat(date_from).replace(tzinfo=timezone.utc).timestamp()))
    if date_to:
        # inclusive end-of-day
        params.append(int(datetime.fromisoformat(date_to).replace(tzinfo=timezone.utc).timestamp()) + 86399)
        where.append("received_at_epoch <= ?")
    clause = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM messages WHERE {clause}", params).fetchone()[0]
    rows = conn.execute(
        f"""SELECT * FROM messages WHERE {clause}
            ORDER BY received_at_epoch DESC, event_id
            LIMIT ? OFFSET ?""",
        params + [size, (max(page, 1) - 1) * size],
    ).fetchall()
    return rows, total


def get_message(conn: sqlite3.Connection, event_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM messages WHERE event_id = ?", (event_id,)).fetchone()


def get_device_state(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM device_state ORDER BY last_seen_epoch DESC LIMIT 1"
    ).fetchone()


def stats(conn: sqlite3.Connection) -> dict:
    """Aggregates for /metrics. Cheap: two indexed scans + device_state row."""
    row = conn.execute(
        "SELECT COUNT(*), MAX(received_at_epoch) FROM messages WHERE event_type = 'sms:received'"
    ).fetchone()
    device = get_device_state(conn)
    return {
        "messages_total": row[0] or 0,
        "last_message_epoch": row[1] or 0,
        "phone_last_seen_epoch": device["last_seen_epoch"] if device else 0,
        "last_app_started_epoch": (device["last_app_started_epoch"] or 0) if device else 0,
    }


def pretty_raw_json(raw: str) -> str:
    try:
        return json.dumps(json.loads(raw), indent=2, sort_keys=True)
    except (ValueError, TypeError):
        return raw
