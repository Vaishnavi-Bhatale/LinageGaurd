import audit.audit_log as audit_log


def test_audit_log_decision_and_review(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_log, "DB_PATH", tmp_path / "audit.db")
    audit_log._initialize()

    audit_id = audit_log.log_decision(
        raw_sql="UPDATE orders SET status = 'shipped' WHERE id = 1",
        agent_id="sales_agent",
        table_name="orders",
        operation="UPDATE",
        decision="APPROVE",
        label="safe",
        reason="Normal targeted update",
        rule_override=False,
        query_id="abc123",
    )

    entry = audit_log.get_entry(audit_id)
    assert entry["review_status"] == "not_required"
    assert entry["query_id"] == "abc123"
    assert entry["human_override"] == 0
    assert audit_log.get_entries({"agent_id": "sales_agent"})[0]["id"] == audit_id

    reviewed = audit_log.update_review(
        audit_id,
        "approved",
        "reviewer@example.com",
        "Reviewed and accepted",
    )
    assert reviewed["review_status"] == "approved"
    assert reviewed["reviewed_by"] == "reviewer@example.com"
    assert reviewed["reviewed_at"] is not None


def test_initialize_migrates_existing_audit_table(tmp_path, monkeypatch):
    import sqlite3

    database = tmp_path / "legacy-audit.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE audit_log (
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
        connection.execute(
            """
            INSERT INTO audit_log
                (raw_sql, decision, review_status, created_at)
            VALUES ('DELETE FROM orders', 'BLOCK', 'pending', '2026-12-01')
            """
        )

    monkeypatch.setattr(audit_log, "DB_PATH", database)
    audit_log._initialize()

    assert audit_log.get_entry(1)["human_override"] == 0


def test_audit_entries_respect_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_log, "DB_PATH", tmp_path / "audit.db")
    audit_log._initialize()
    for query_id in ("first", "second"):
        audit_log.log_decision(
            raw_sql="SELECT id FROM orders",
            agent_id="sales_agent",
            table_name="orders",
            operation="SELECT",
            decision="APPROVE",
            label="safe",
            reason="Safe",
            rule_override=False,
            query_id=query_id,
        )

    assert len(audit_log.get_entries(limit=1)) == 1


def test_clear_entries_removes_seeded_audit_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_log, "DB_PATH", tmp_path / "audit.db")
    audit_log._initialize()
    audit_log.log_decision(
        raw_sql="UPDATE orders SET total_price = 5500 WHERE id = 1",
        agent_id="billing_agent",
        table_name="orders",
        operation="UPDATE",
        decision="APPROVE",
        label="safe",
        reason="Seeded query",
        rule_override=False,
        query_id="culprit",
    )

    audit_log.clear_entries()

    assert audit_log.get_entries() == []


def test_block_review_defaults_to_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_log, "DB_PATH", tmp_path / "audit.db")
    audit_log._initialize()

    audit_id = audit_log.log_decision(
        raw_sql="DELETE FROM orders",
        agent_id="unknown",
        table_name="orders",
        operation="DELETE",
        decision="BLOCK",
        label="risky",
        reason="Missing WHERE",
        rule_override=True,
    )

    assert audit_log.get_entry(audit_id)["review_status"] == "pending"
