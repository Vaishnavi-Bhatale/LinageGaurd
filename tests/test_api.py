import os

os.environ.setdefault("NEO4J_URI", "bolt://localhost:7687")
os.environ.setdefault("NEO4J_USERNAME", "neo4j")
os.environ.setdefault("NEO4J_PASSWORD", "test")

from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

import api.main as api


client = TestClient(api.app)


def test_evaluate_endpoint_returns_one_result_per_statement(monkeypatch):
    submitted = []
    logged_agents = []

    def fake_evaluate(parsed, _timings=None):
        submitted.append(parsed["raw_sql"])
        return {
            "decision": "APPROVE",
            "label": "safe",
            "reason": "Mocked Gemini decision",
            "signals": {},
            "rule_override": False,
        }

    audit_ids = iter((1, 2))

    def fake_log_decision(**kwargs):
        logged_agents.append(kwargs["agent_id"])
        return next(audit_ids)

    def fake_add_query(**_kwargs):
        return None

    monkeypatch.setattr(api.pipeline, "evaluate_query", fake_evaluate)
    monkeypatch.setattr(api.pipeline, "log_decision", fake_log_decision)
    monkeypatch.setattr(api.pipeline, "add_query_to_graph", fake_add_query)

    response = client.post(
        "/queries/evaluate",
        json={
            "sql": "UPDATE orders SET status = 'shipped' WHERE id = 1;"
            " SELECT id FROM orders",
            "agent_id": "sales_agent",
        },
    )

    assert response.status_code == 200
    assert [item["audit_id"] for item in response.json()] == [1, 2]
    assert [item["raw_sql"] for item in response.json()] == [
        "UPDATE orders SET status = 'shipped' WHERE id = 1",
        "SELECT id FROM orders",
    ]
    assert len(submitted) == 2
    assert logged_agents == ["sales_agent", "sales_agent"]
    assert all("timings_ms" in result for result in response.json())


def test_evaluate_endpoint_rejects_invalid_sql(monkeypatch):
    def unexpected_submit(*_args, **_kwargs):
        raise AssertionError("invalid input must not be submitted")

    monkeypatch.setattr(
        api.pipeline,
        "submit_query",
        unexpected_submit,
    )

    response = client.post("/queries/evaluate", json={"sql": "UPDATE"})

    assert response.status_code == 400
    assert response.json()["detail"].startswith("Invalid SQL:")


def test_review_errors_use_clear_http_status_codes(monkeypatch):
    def already_reviewed(*_args, **_kwargs):
        raise api.review_service.ReviewAlreadyHandledError(
            "Audit id 12 was already reviewed as rejected"
        )

    monkeypatch.setattr(
        api.review_service,
        "approve",
        already_reviewed,
    )

    response = client.post(
        "/reviews/12/approve", json={"reviewer": "reviewer@example.com"}
    )

    assert response.status_code == 409
    assert "already reviewed as rejected" in response.json()["detail"]


def test_neo4j_failure_returns_service_unavailable(monkeypatch):
    monkeypatch.setattr(
        api.neo4j_client,
        "verify_connection",
        lambda: (_ for _ in ()).throw(ServiceUnavailable("offline")),
    )

    response = client.get("/health")

    assert response.status_code == 503
    assert "Neo4j is unavailable" in response.json()["detail"]


def test_audit_endpoint_maps_filters_and_limit(monkeypatch):
    observed = {}

    def fake_get_entries(filters, limit):
        observed.update(filters)
        observed["limit"] = limit
        return []

    monkeypatch.setattr(api.audit_log, "get_entries", fake_get_entries)

    response = client.get(
        "/audit?decision=BLOCK&agent_id=support_agent&table=orders&limit=12"
    )

    assert response.status_code == 200
    assert observed == {
        "decision": "BLOCK",
        "agent_id": "support_agent",
        "table_name": "orders",
        "limit": 12,
    }


def test_trace_endpoint_maps_row_and_values(monkeypatch):
    observed = {}

    def fake_trace(table, column, **kwargs):
        observed.update(table=table, column=column, **kwargs)
        return {"candidates": []}

    monkeypatch.setattr(api, "trace_corruption", fake_trace)

    response = client.get(
        "/trace?table=orders&column=total_price&row_id=1&observed=5500&expected=55000"
    )

    assert response.status_code == 200
    assert observed == {
        "table": "orders",
        "column": "total_price",
        "row_filter": {"id": 1},
        "observed_value": 5500,
        "expected_value": 55000,
    }


def test_openapi_docs_are_available():
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_static_ui_is_served_from_root():
    assert client.get("/").status_code == 200
    assert client.get("/app.js").status_code == 200
    assert client.get("/style.css").status_code == 200
