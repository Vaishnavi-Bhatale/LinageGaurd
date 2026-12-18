import os

os.environ.setdefault("NEO4J_URI", "bolt://localhost:7687")
os.environ.setdefault("NEO4J_USERNAME", "neo4j")
os.environ.setdefault("NEO4J_PASSWORD", "test")

from gatekeeper.llm_risk_checker import GeminiUnavailableError
import services.pipeline as pipeline


def test_submit_query_approve_logs_and_writes(monkeypatch):
    monkeypatch.setattr(
        pipeline,
        "evaluate_query",
        lambda parsed, timings=None: {
            "decision": "APPROVE",
            "label": "safe",
            "reason": "Targeted update",
            "signals": {},
            "rule_override": False,
        },
    )
    monkeypatch.setattr(pipeline, "log_decision", lambda **kwargs: 42)
    written = {}

    def fake_add(**kwargs):
        written.update(kwargs)

    monkeypatch.setattr(pipeline, "add_query_to_graph", fake_add)

    result = pipeline.submit_query(
        "UPDATE orders SET status = 'shipped' WHERE id = 1",
        agent_id="sales_agent",
    )

    assert result["decision"] == "APPROVE"
    assert result["audit_id"] == 42
    assert result["query_id"]
    assert written["agent_id"] == "sales_agent"
    assert written["where_clause"] == "id = 1"
    assert "graph_write" in result["timings_ms"]


def test_submit_query_gemini_failure_uses_rules(monkeypatch):
    def unavailable(parsed, timings=None):
        raise GeminiUnavailableError("mocked Gemini outage")

    monkeypatch.setattr(pipeline, "evaluate_query", unavailable)
    monkeypatch.setattr(pipeline, "log_decision", lambda **kwargs: 43)

    def unexpected_add(**kwargs):
        raise AssertionError("blocked query should not be written")

    monkeypatch.setattr(pipeline, "add_query_to_graph", unexpected_add)

    result = pipeline.submit_query("DELETE FROM orders")

    assert result["decision"] == "BLOCK"
    assert result["degraded"] is True
    assert result["rule_override"] is True
    assert result["audit_id"] == 43


def test_finalize_blocked_rewrites_original_timestamp(monkeypatch):
    monkeypatch.setattr(
        pipeline,
        "get_entry",
        lambda audit_id: {
            "id": audit_id,
            "query_id": "blocked-id",
            "raw_sql": "DELETE FROM orders WHERE id = 1",
            "agent_id": "support_agent",
            "table_name": "orders",
            "operation": "DELETE",
            "created_at": "2026-12-01T09:00:00+00:00",
        },
    )
    written = {}
    monkeypatch.setattr(pipeline, "add_query_to_graph", lambda **kwargs: written.update(kwargs))

    result = pipeline.finalize_blocked(7)

    assert result["query_id"] == "blocked-id"
    assert written["agent_id"] == "support_agent"
    assert written["timestamp"].isoformat() == "2026-12-01T09:00:00+00:00"
