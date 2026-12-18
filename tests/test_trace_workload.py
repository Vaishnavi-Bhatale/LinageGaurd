import hashlib
import json

from eval.trace_eval import build_trace_workload


def test_workload_is_deterministic_and_has_query_ids(monkeypatch, tmp_path):
    graph_calls = []
    monkeypatch.setattr(build_trace_workload, "verify_connection", lambda: None)
    monkeypatch.setattr(build_trace_workload, "reset_graph", lambda: None)
    monkeypatch.setattr(build_trace_workload, "setup_schema", lambda: None)
    monkeypatch.setattr(
        build_trace_workload.audit_log, "clear_entries", lambda: None
    )

    def add_query_to_graph(**kwargs):
        graph_calls.append(kwargs)
        key = "{}|{}|{}".format(
            kwargs["raw_sql"], kwargs["agent_id"], kwargs["timestamp"].isoformat()
        )
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    monkeypatch.setattr(
        build_trace_workload, "add_query_to_graph", add_query_to_graph
    )
    monkeypatch.setattr(
        build_trace_workload,
        "add_queries_to_graph",
        lambda queries: [add_query_to_graph(**query) for query in queries],
    )
    first_path = tmp_path / "first.json"
    second_path = tmp_path / "second.json"

    first = build_trace_workload.generate_workload(first_path)
    first_graph_calls = list(graph_calls)
    graph_calls.clear()
    second = build_trace_workload.generate_workload(second_path)

    assert first == second
    assert first_path.read_text(encoding="utf-8") == second_path.read_text(
        encoding="utf-8"
    )
    assert first["scenario_count"] == 55
    assert len(first["scenarios"]) == first["scenario_count"]
    assert set(build_trace_workload.SCENARIO_CATEGORIES) == {
        scenario["category"] for scenario in first["scenarios"]
    }
    assert all(
        sum(scenario["category"] == category for scenario in first["scenarios"]) == 5
        for category in build_trace_workload.SCENARIO_CATEGORIES
    )
    no_observed = [
        scenario
        for scenario in first["scenarios"]
        if scenario["category"] == "no_observed_value"
    ]
    assert all("observed_value" not in scenario for scenario in no_observed)

    graph_query_ids = {
        hashlib.sha1(
            "{}|{}|{}".format(
                call["raw_sql"], call["agent_id"], call["timestamp"].isoformat()
            ).encode()
        ).hexdigest()[:16]
        for call in first_graph_calls
    }
    assert all(
        scenario["query_id"] in graph_query_ids for scenario in first["scenarios"]
    )
    assert all(scenario["target_id"] in range(1, 7) for scenario in first["scenarios"])
    assert json.loads(first_path.read_text(encoding="utf-8")) == first

    calls_by_query_id = {
        hashlib.sha1(
            "{}|{}|{}".format(
                call["raw_sql"], call["agent_id"], call["timestamp"].isoformat()
            ).encode()
        ).hexdigest()[:16]: call
        for call in first_graph_calls
    }
    scenarios_by_category = {
        category: [
            scenario
            for scenario in first["scenarios"]
            if scenario["category"] == category
        ]
        for category in build_trace_workload.SCENARIO_CATEGORIES
    }
    for scenario in scenarios_by_category["computed_update"]:
        culprit = calls_by_query_id[scenario["query_id"]]
        assert culprit["raw_sql"] == (
            "UPDATE orders SET total_price = total_price * 0.1 WHERE id = {}".format(
                scenario["target_id"]
            )
        )
        assert scenario["observed_value"] == scenario["expected_value"] * 0.1
    for scenario in scenarios_by_category["culprit_not_latest"]:
        culprit = calls_by_query_id[scenario["query_id"]]
        later_writes = [
            call
            for call in first_graph_calls
            if call["agent_id"] == "sales_agent"
            and call["timestamp"] > culprit["timestamp"]
            and (call["timestamp"] - culprit["timestamp"]).total_seconds() < 180
            and "SET total_price" in call["raw_sql"]
            and "WHERE id = {}".format(scenario["target_id"]) in call["raw_sql"]
        ]
        assert len(later_writes) == 2
        assert all(
            call["raw_sql"].split("SET total_price = ", 1)[1].split()[0]
            != str(scenario["observed_value"])
            for call in later_writes
        )
    for scenario in scenarios_by_category["same_value_decoy"]:
        culprit = calls_by_query_id[scenario["query_id"]]
        scenario_calls = [
            call
            for call in first_graph_calls
            if abs((call["timestamp"] - culprit["timestamp"]).total_seconds()) < 180
            and "SET total_price" in call["raw_sql"]
        ]
        decoy = next(
            call
            for call in scenario_calls
            if call["agent_id"] == "inventory_agent"
            and call["timestamp"] < culprit["timestamp"]
        )
        benign = next(
            call
            for call in scenario_calls
            if call["agent_id"] == "sales_agent"
            and call["timestamp"] > culprit["timestamp"]
        )
        decoy_row = int(decoy["raw_sql"].rsplit("id = ", 1)[1])
        assert decoy_row != scenario["target_id"]
        assert str(scenario["observed_value"]) in decoy["raw_sql"]
        assert "id = {}".format(scenario["target_id"]) in benign["raw_sql"]
        assert str(scenario["expected_value"]) in benign["raw_sql"]
