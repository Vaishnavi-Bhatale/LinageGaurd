import sqlite3
from datetime import datetime, timezone
from pathlib import Path


DB_PATH = Path(__file__).resolve().parent / "audit.db"


def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _initialize():
    with _connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                query_id TEXT,
                raw_sql TEXT NOT NULL,
                agent_id TEXT,
                table_name TEXT,
                operation TEXT,
                decision TEXT NOT NULL,
                label TEXT,
                reason TEXT,
                rule_override INTEGER NOT NULL DEFAULT 0,
                review_status TEXT NOT NULL,
                reviewed_by TEXT,
                reviewed_at TEXT,
                review_note TEXT,
                created_at TEXT NOT NULL
            )
            """
        )


_initialize()


def log_decision(raw_sql, agent_id, table_name, operation, decision, label,
                 reason, rule_override, query_id=None, review_status=None,
                 created_at=None):
    if review_status is None:
        review_status = "pending" if decision == "BLOCK" else "not_required"
    if created_at is None:
        created_at = _utc_now()

    with _connect() as connection:
        cursor = connection.execute(
            """
            INSERT INTO audit_log (
                query_id, raw_sql, agent_id, table_name, operation,
                decision, label, reason, rule_override, review_status,
                reviewed_by, reviewed_at, review_note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?)
            """,
            (
                query_id, raw_sql, agent_id, table_name, operation,
                decision, label, reason, 1 if rule_override else 0,
                review_status, created_at,
            ),
        )
        return cursor.lastrowid


def get_entries(filters=None, **kwargs):
    filters = dict(filters or {})
    filters.update(kwargs)
    allowed = {
        "query_id", "raw_sql", "agent_id", "table_name", "operation",
        "decision", "label", "review_status", "reviewed_by",
    }
    clauses = []
    values = []
    for key, value in filters.items():
        if key not in allowed:
            raise ValueError("Unsupported audit filter: {}".format(key))
        if key == "raw_sql":
            clauses.append("raw_sql LIKE ?")
            values.append("%{}%".format(value))
        else:
            clauses.append("{} = ?".format(key))
            values.append(value)

    sql = "SELECT * FROM audit_log"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC"

    with _connect() as connection:
        return [dict(row) for row in connection.execute(sql, values).fetchall()]


def get_entry(id):
    with _connect() as connection:
        row = connection.execute(
            "SELECT * FROM audit_log WHERE id = ?",
            (id,),
        ).fetchone()
        return dict(row) if row else None


def update_review(id, status, reviewer, note):
    with _connect() as connection:
        cursor = connection.execute(
            """
            UPDATE audit_log
            SET review_status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ?
            WHERE id = ?
            """,
            (status, reviewer, _utc_now(), note, id),
        )
        if cursor.rowcount == 0:
            return None
        row = connection.execute(
            "SELECT * FROM audit_log WHERE id = ?",
            (id,),
        ).fetchone()
        return dict(row)
