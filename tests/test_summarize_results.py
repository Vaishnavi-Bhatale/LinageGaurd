import csv

from eval.summarize_results import write_summary


def _write_results(path, rows):
    with path.open("w", newline="", encoding="utf-8") as result_file:
        writer = csv.DictWriter(
            result_file,
            fieldnames=["id", "category", "sql", "expected", "decision"],
        )
        writer.writeheader()
        writer.writerows(rows)


def test_write_summary_pools_runs_and_excludes_errors(tmp_path, capsys):
    run1 = tmp_path / "results_run1.csv"
    run2 = tmp_path / "results_run2.csv"
    _write_results(
        run1,
        [
            {"id": "q1", "category": "basic", "sql": "SELECT 1", "expected": "ALLOW", "decision": "ALLOW"},
            {"id": "q2", "category": "risky", "sql": "DELETE", "expected": "BLOCK", "decision": "BLOCK"},
            {"id": "q3", "category": "basic", "sql": "SELECT 2", "expected": "ALLOW", "decision": "ERROR"},
        ],
    )
    _write_results(
        run2,
        [
            {"id": "q1", "category": "basic", "sql": "SELECT 1", "expected": "ALLOW", "decision": "BLOCK"},
            {"id": "q2", "category": "risky", "sql": "DELETE", "expected": "BLOCK", "decision": "ERROR"},
            {"id": "q3", "category": "basic", "sql": "SELECT 2", "expected": "ALLOW", "decision": "ALLOW"},
        ],
    )

    output_path = write_summary(
        [str(tmp_path / "results_run*.csv")], "tiny", tmp_path / "eval"
    )
    summary = output_path.read_text(encoding="utf-8")

    assert "Runs: 2" in summary
    assert "Valid query decisions used: 4" in summary
    assert "ERROR rows excluded: 2" in summary
    assert "| 1 | 1 | 2 | 0 |" in summary
    assert "| 0.500 | 1.000 | 0.333 | 0.750 |" in summary
    assert "| basic | 2/3 |" in summary
    assert "| risky | 1/1 |" in summary
    assert "| q1 | basic | SELECT 1 | ALLOW | 1 of 2 runs |" in summary
    assert "q2 | risky | DELETE" not in summary
    assert capsys.readouterr().out.startswith("# Evaluation results: tiny")
