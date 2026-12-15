import audit.audit_log as audit_log
import services.review_service as review_service


def _pending_entry():
    return audit_log.log_decision(
        raw_sql="DELETE FROM orders WHERE id = 1",
        agent_id="support_agent",
        table_name="orders",
        operation="DELETE",
        decision="BLOCK",
        label="risky",
        reason="Requires human review",
        rule_override=False,
    )


def test_approve_finalizes_once_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_log, "DB_PATH", tmp_path / "audit.db")
    audit_log._initialize()
    audit_id = _pending_entry()
    finalized = []
    monkeypatch.setattr(
        review_service,
        "finalize_blocked",
        lambda _entry_id: finalized.append(_entry_id),
    )

    approved = review_service.approve(audit_id, "reviewer@example.com", "Approved")
    repeated = review_service.approve(audit_id, "another@example.com", "Retry")

    assert approved["review_status"] == "approved"
    assert approved["human_override"] == 1
    assert approved["reviewed_by"] == "reviewer@example.com"
    assert repeated == approved
    assert finalized == [audit_id]
    assert review_service.list_pending() == []


def test_review_unknown_and_already_reviewed_ids_have_clear_errors(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(audit_log, "DB_PATH", tmp_path / "audit.db")
    audit_log._initialize()
    audit_id = _pending_entry()
    monkeypatch.setattr(review_service, "finalize_blocked", lambda entry_id: None)
    review_service.reject(audit_id, "reviewer@example.com")

    try:
        review_service.approve(audit_id, "reviewer@example.com")
    except review_service.ReviewAlreadyHandledError as error:
        assert "already reviewed as rejected" in str(error)
    else:
        raise AssertionError("Expected an already-reviewed error")

    try:
        review_service.reject(9999, "reviewer@example.com")
    except review_service.ReviewNotFoundError as error:
        assert "Unknown audit id: 9999" in str(error)
    else:
        raise AssertionError("Expected an unknown-id error")
