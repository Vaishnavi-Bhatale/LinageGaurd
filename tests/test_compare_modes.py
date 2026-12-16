import csv

from eval import compare_modes


def test_summarize_uses_only_valid_decisions_and_real_latencies():
    summary = compare_modes._summarize(
        [
            {"expected": "BLOCK", "decision": "BLOCK", "t_guard": "0.01"},
            {"expected": "ALLOW", "decision": "BLOCK", "t_guard": "0.03"},
            {"expected": "ALLOW", "decision": "ERROR", "t_guard": "0.05"},
        ]
    )

    assert summary == {
        "query_decisions": 2,
        "precision": 0.5,
        "recall": 1.0,
        "fpr": 1.0,
        "accuracy": 0.5,
        "latency": 30.0,
    }


def test_write_comparison_groups_only_mode_result_files(tmp_path):
    rows = [
        {"expected": "BLOCK", "decision": "BLOCK", "t_guard": "0.01"},
        {"expected": "ALLOW", "decision": "ALLOW", "t_guard": "0.03"},
    ]
    result_path = tmp_path / "results_rules_workload_small_run1.csv"
    with result_path.open("w", newline="", encoding="utf-8") as result_file:
        writer = csv.DictWriter(
            result_file, fieldnames=("expected", "decision", "t_guard")
        )
        writer.writeheader()
        writer.writerows(rows)
    (tmp_path / "results_run1.csv").write_text("not a mode result")

    output_path = tmp_path / "mode_comparison.md"
    compare_modes.write_comparison(tmp_path, output_path)

    report = output_path.read_text(encoding="utf-8")
    assert "Metrics are pooled across runs" in report
    assert (
        "| rules | workload_small | 1 | 2 | 1.000 | 1.000 | "
        "0.000 | 1.000 | 20.000 |"
    ) in report
    assert "results_run1.csv" not in report
