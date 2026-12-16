import pytest

from tracer import tracer


def _writer(query_id, sql, agent_id, timestamp, operation="UPDATE"):
    return {
        "query_id": query_id,
        "raw_sql": sql,
        "agent_id": agent_id,
        "timestamp": timestamp,
        "operation": operation,
    }


def _stub_graph(monkeypatch, writers):
    monkeypatch.setattr(tracer, "get_column_writers", lambda table, column: writers)
    monkeypatch.setattr(
        tracer, "get_column_readers", lambda table, column, timestamp, agent: []
    )
    monkeypatch.setattr(tracer, "get_table_history", lambda table, limit=100: [])
    monkeypatch.setattr(tracer, "get_audit_entries", lambda query_id: [])


def test_corrupt_writer_ranks_first_and_other_row_decoy_is_filtered(monkeypatch):
    writers = [
        _writer(
            "bad",
            "UPDATE orders SET total_price = 5500 WHERE id = 1",
            "billing_agent",
            "2026-12-01T10:00:00+00:00",
        ),
        _writer(
            "good",
            "UPDATE orders SET total_price = 55000 WHERE id = 1",
            "sales_agent",
            "2026-12-01T09:00:00+00:00",
        ),
        _writer(
            "decoy",
            "UPDATE orders SET total_price = 1200 WHERE id = 2",
            "sales_agent",
            "2026-12-01T10:30:00+00:00",
        ),
    ]
    _stub_graph(monkeypatch, writers)

    result = tracer.trace_corruption(
        "orders",
        "total_price",
        row_filter="id=1",
        observed_value=5500,
        expected_value=55000,
    )

    assert result["candidates"][0]["query_id"] == "bad"
    assert result["candidates"][0]["agent_id"] == "billing_agent"
    assert "decoy" not in {candidate["query_id"] for candidate in result["candidates"]}


def test_computed_update_matches_observed_value_from_previous_literal(monkeypatch):
    writers = [
        _writer(
            "previous",
            "UPDATE orders SET total_price = 55000 WHERE id = 1",
            "sales_agent",
            "2026-12-01T08:00:00+00:00",
        ),
        _writer(
            "stale",
            "UPDATE orders SET total_price = 5500 WHERE id = 1",
            "billing_agent",
            "2026-12-01T09:00:00+00:00",
        ),
        _writer(
            "computed",
            "UPDATE orders SET total_price = total_price * 0.1 WHERE id = 1",
            "billing_agent",
            "2026-12-01T10:00:00+00:00",
        ),
    ]
    _stub_graph(monkeypatch, writers)

    result = tracer.trace_corruption(
        "orders",
        "total_price",
        row_filter="id=1",
        observed_value=5500,
        expected_value=55000,
        signals=("value",),
    )

    assert result["candidates"][0]["query_id"] == "computed"
    assert result["candidates"][0]["score"] == 1.0
    assert "SET expression evaluates to the observed value" in result["candidates"][0]["reasons"]


@pytest.mark.parametrize(
    ("expression", "expected_score"),
    [
        ("total_price * 2", 0.30103),
        ("total_price + 50", 0.176091),
        ("total_price - 50", 0.30103),
        ("total_price / 2", 0.30103),
    ],
)
def test_computed_update_anomaly_uses_evaluated_value(
    monkeypatch, expression, expected_score
):
    writers = [
        _writer(
            "previous",
            "UPDATE orders SET total_price = 100 WHERE id = 1",
            "sales_agent",
            "2026-12-01T08:00:00+00:00",
        ),
        _writer(
            "computed",
            "UPDATE orders SET total_price = {} WHERE id = 1".format(expression),
            "billing_agent",
            "2026-12-01T09:00:00+00:00",
        ),
    ]
    _stub_graph(monkeypatch, writers)

    result = tracer.trace_corruption(
        "orders",
        "total_price",
        row_filter="id=1",
        signals=("anomaly",),
    )

    computed = next(
        candidate for candidate in result["candidates"]
        if candidate["query_id"] == "computed"
    )
    assert computed["score"] == pytest.approx(expected_score)


def test_uncomputable_update_expression_gets_neutral_anomaly(monkeypatch):
    writers = [
        _writer(
            "previous",
            "UPDATE orders SET total_price = 100 WHERE id = 1",
            "sales_agent",
            "2026-12-01T08:00:00+00:00",
        ),
        _writer(
            "uncomputable",
            "UPDATE orders SET total_price = ROUND(total_price) WHERE id = 1",
            "billing_agent",
            "2026-12-01T09:00:00+00:00",
        ),
    ]
    _stub_graph(monkeypatch, writers)

    result = tracer.trace_corruption(
        "orders",
        "total_price",
        row_filter="id=1",
        signals=("anomaly",),
    )

    uncomputable = next(
        candidate for candidate in result["candidates"]
        if candidate["query_id"] == "uncomputable"
    )
    assert uncomputable["score"] == 0.5
    assert "Anomaly neutral because SET expression could not be evaluated" in uncomputable["reasons"]


def test_no_where_update_is_kept_for_requested_row(monkeypatch):
    writer = _writer(
        "all-rows",
        "UPDATE orders SET total_price = 0",
        "billing_agent",
        "2026-12-01T10:00:00+00:00",
    )
    _stub_graph(monkeypatch, [writer])

    result = tracer.trace_corruption(
        "orders", "total_price", row_filter="id=1", observed_value=0
    )

    assert [candidate["query_id"] for candidate in result["candidates"]] == ["all-rows"]
    assert result["candidates"][0]["uncertain"] is False


def test_insert_candidates_are_filtered_by_values_and_uncertainty_is_penalized(
    monkeypatch,
):
    writers = [
        _writer(
            "matching-insert",
            "INSERT INTO orders (id, total_price) VALUES (1, 5500)",
            "sales_agent",
            "2026-12-01T10:00:00+00:00",
            operation="INSERT",
        ),
        _writer(
            "other-row-insert",
            "INSERT INTO orders (id, total_price) VALUES (2, 1200)",
            "sales_agent",
            "2026-12-01T10:30:00+00:00",
            operation="INSERT",
        ),
        _writer(
            "unknown-row-insert",
            "INSERT INTO orders (total_price) VALUES (9000)",
            "sales_agent",
            "2026-12-01T11:00:00+00:00",
            operation="INSERT",
        ),
    ]
    _stub_graph(monkeypatch, writers)

    result = tracer.trace_corruption(
        "orders",
        "total_price",
        row_filter="id=1",
        observed_value=5500,
        signals=("recency",),
    )

    assert [item["query_id"] for item in result["candidates"]] == [
        "unknown-row-insert",
        "matching-insert",
    ]
    assert result["candidates"][0]["uncertain"] is True
    assert result["candidates"][0]["score"] == 0.5
    assert result["candidates"][1]["uncertain"] is False


def test_delete_queries_count_as_candidates(monkeypatch):
    writers = [
        _writer(
            "delete",
            "DELETE FROM orders WHERE id = 1",
            "billing_agent",
            "2026-12-01T10:00:00+00:00",
            operation="DELETE",
        )
    ]
    _stub_graph(monkeypatch, writers)

    result = tracer.trace_corruption(
        "orders", "total_price", row_filter="id=1", observed_value=5500
    )

    assert [candidate["query_id"] for candidate in result["candidates"]] == ["delete"]


def test_delete_has_maximum_anomaly_and_risk_score(monkeypatch):
    writers = [
        _writer(
            "delete",
            "DELETE FROM orders WHERE id = 1",
            "billing_agent",
            "2026-12-01T10:00:00+00:00",
            operation="DELETE",
        ),
        _writer(
            "update",
            "UPDATE orders SET total_price = 55000 WHERE id = 1",
            "sales_agent",
            "2026-12-01T09:00:00+00:00",
        ),
    ]
    _stub_graph(monkeypatch, writers)

    result = tracer.trace_corruption(
        "orders",
        "total_price",
        row_filter="id=1",
        expected_value=55000,
        signals=("anomaly", "risk"),
    )

    scores = {
        candidate["query_id"]: candidate["score"]
        for candidate in result["candidates"]
    }
    assert scores["delete"] == 1.0
    assert scores["delete"] > scores["update"]


def test_same_agent_later_reader_is_not_propagated(monkeypatch):
    writer = _writer(
        "root",
        "UPDATE orders SET total_price = 5500 WHERE id = 1",
        "billing_agent",
        "2026-12-01T10:00:00+00:00",
    )
    _stub_graph(monkeypatch, [writer])
    monkeypatch.setattr(
        tracer,
        "get_column_readers",
        lambda *args: [
            {
                "query_id": "same-agent-read",
                "raw_sql": "SELECT total_price FROM orders WHERE id = 1",
                "agent_id": "billing_agent",
                "timestamp": "2026-12-01T11:00:00+00:00",
            }
        ],
    )

    result = tracer.trace_corruption(
        "orders", "total_price", row_filter="id=1", observed_value=5500
    )

    assert result["propagation"] == []


def test_fallback_skips_different_row_and_corrupted_column_only(monkeypatch):
    writer = _writer(
        "root",
        "UPDATE orders SET total_price = 5500 WHERE id = 1",
        "billing_agent",
        "2026-12-01T10:00:00+00:00",
    )
    _stub_graph(monkeypatch, [writer])
    monkeypatch.setattr(tracer, "get_column_readers", lambda *args: [])
    monkeypatch.setattr(
        tracer,
        "get_table_history",
        lambda table, limit=100: [
            {
                "query_id": "different-row",
                "raw_sql": "UPDATE orders SET status = 'shipped' WHERE id = 2",
                "agent_id": "sales_agent",
                "timestamp": "2026-12-01T11:00:00+00:00",
                "operation": "UPDATE",
            },
            {
                "query_id": "same-row",
                "raw_sql": "UPDATE orders SET status = 'shipped' WHERE id = 1",
                "agent_id": "sales_agent",
                "timestamp": "2026-12-01T11:30:00+00:00",
                "operation": "UPDATE",
            },
            {
                "query_id": "same-column",
                "raw_sql": "UPDATE orders SET total_price = 6000 WHERE id = 1",
                "agent_id": "sales_agent",
                "timestamp": "2026-12-01T11:45:00+00:00",
                "operation": "UPDATE",
            },
        ],
    )

    result = tracer.trace_corruption(
        "orders", "total_price", row_filter="id=1", observed_value=5500
    )

    assert [item["query_id"] for item in result["propagation"]] == ["same-row"]
    assert result["propagation"][0]["label"] == "possible"
