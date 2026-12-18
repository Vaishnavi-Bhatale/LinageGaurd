import seed_data


def test_seed_logs_queries_and_reset_clears_audit_before_seeding(monkeypatch):
    events = []
    parsed = {
        "raw_sql": "UPDATE orders SET total_price = 5500 WHERE id = 1",
        "operation": "UPDATE",
        "table": "orders",
        "columns": ["total_price"],
        "where_clause": "id = 1",
    }

    monkeypatch.setattr(seed_data, "verify_connection", lambda: events.append("verify"))
    monkeypatch.setattr(seed_data, "reset_graph", lambda: events.append("reset_graph"))
    monkeypatch.setattr(
        seed_data.audit_log, "clear_entries", lambda: events.append("clear_audit")
    )
    monkeypatch.setattr(seed_data, "setup_schema", lambda: events.append("setup"))
    monkeypatch.setattr(
        seed_data, "build_baseline", lambda: [("billing_agent", parsed["raw_sql"])]
    )
    monkeypatch.setattr(seed_data, "parse_query", lambda sql: parsed)

    def add_query_to_graph(**kwargs):
        events.append(("graph", kwargs))
        return "query-1"

    def log_decision(**kwargs):
        events.append(("audit", kwargs))

    monkeypatch.setattr(seed_data, "add_query_to_graph", add_query_to_graph)
    monkeypatch.setattr(seed_data.audit_log, "log_decision", log_decision)
    monkeypatch.setattr(seed_data.sys, "argv", ["seed_data.py", "--reset"])

    seed_data.main()

    assert events[:4] == ["verify", "reset_graph", "clear_audit", "setup"]
    graph_event, audit_event = events[4:]
    assert graph_event[0] == "graph"
    assert audit_event[0] == "audit"
    assert audit_event[1]["query_id"] == "query-1"
    assert audit_event[1]["agent_id"] == "billing_agent"
    assert audit_event[1]["decision"] == "APPROVE"
    assert audit_event[1]["review_status"] == "not_required"
