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
