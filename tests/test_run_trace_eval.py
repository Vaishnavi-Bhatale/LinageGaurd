from eval.trace_eval import run_trace_eval


def test_ground_truth_rank_uses_candidate_position():
    candidates = [
        {"query_id": "first", "rank": 1},
        {"query_id": "target", "rank": 2},
        {"query_id": "last", "rank": 3},
    ]

    assert run_trace_eval._ground_truth_rank(candidates, "target") == 2
    assert run_trace_eval._ground_truth_rank(candidates, "missing") is None


def test_calculate_metrics_handles_missing_ground_truth():
    rows = [
        {
            "ground_truth_rank": "1",
            "top_1": "1",
            "top_3": "1",
            "latency_ms": "10",
        },
        {
            "ground_truth_rank": "",
            "top_1": "0",
            "top_3": "0",
            "latency_ms": "30",
        },
    ]

    metrics = run_trace_eval.calculate_metrics(rows)

    assert metrics["n"] == 2
    assert metrics["found"] == 1
    assert metrics["top_1"] == 0.5
    assert metrics["top_3"] == 0.5
    assert metrics["mrr"] == 0.5
    assert metrics["mean_latency_ms"] == 20
    assert metrics["median_latency_ms"] == 20


def test_summary_lists_every_workload_category(tmp_path):
    output_path = tmp_path / "summary.md"

    run_trace_eval.write_summary([], output_path)

    summary = output_path.read_text(encoding="utf-8")
    assert all(
        "| {} |".format(category) in summary
        for category in run_trace_eval.build_trace_workload.SCENARIO_CATEGORIES
    )


def test_no_observed_value_scenario_omits_trace_argument(monkeypatch):
    observed_arguments = []

    def trace_corruption(**kwargs):
        observed_arguments.append(kwargs)
        return {"timings_ms": {"total": 0}, "candidates": []}

    monkeypatch.setattr(run_trace_eval, "trace_corruption", trace_corruption)
    scenario = {
        "scenario_id": "no-observed-value-01",
        "category": "no_observed_value",
        "table": "orders",
        "column": "total_price",
        "row_filter": "id = 1",
        "expected_value": 55000,
        "query_id": "culprit",
    }

    run_trace_eval._evaluate_scenario(scenario, 1)

    assert len(observed_arguments) == len(run_trace_eval.ABLATIONS)
    assert all("observed_value" not in arguments for arguments in observed_arguments)
