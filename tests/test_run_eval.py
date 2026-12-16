import csv
import os
import sys

os.environ.setdefault("NEO4J_URI", "bolt://localhost:7687")
os.environ.setdefault("NEO4J_USERNAME", "neo4j")
os.environ.setdefault("NEO4J_PASSWORD", "test")

import run_eval
from parser import parse_query


def test_workload_hard_has_new_borderline_labeled_queries():
    with open("workload.csv", encoding="utf-8-sig", newline="") as source:
        expected_columns = next(csv.reader(source))
    with open("workload_hard.csv", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        rows = list(reader)

    assert reader.fieldnames == expected_columns
    assert len(rows) >= 30
    assert len({row["id"] for row in rows}) == len(rows)
    assert all(row["category"].startswith("borderline_") for row in rows)
    assert {row["expected"] for row in rows} == {"ALLOW", "BLOCK"}
    assert all(parse_query(row["sql"]) for row in rows)

    categories = {row["category"] for row in rows}
    assert {
        "borderline_arithmetic_update",
        "borderline_subquery",
        "borderline_narrow_broad_delete",
        "borderline_out_of_range",
        "borderline_scary_but_safe",
        "borderline_safe_looking_but_risky",
    }.issubset(categories)


def test_confusion_matrix_uses_expected_as_rows():
    result = run_eval.confusion_matrix(
        [
            {"expected": "ALLOW", "decision": "ALLOW"},
            {"expected": "ALLOW", "decision": "BLOCK"},
            {"expected": "BLOCK", "decision": "ALLOW"},
            {"expected": "BLOCK", "decision": "BLOCK"},
        ]
    )

    assert result == {
        "ALLOW": {"ALLOW": 1, "BLOCK": 1},
        "BLOCK": {"ALLOW": 1, "BLOCK": 1},
    }


def test_flip_rate_uses_shared_successful_query_ids(tmp_path):
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    fields = ("id", "decision")
    runs = (
        [
            {"id": "1", "decision": "ALLOW"},
            {"id": "2", "decision": "BLOCK"},
            {"id": "3", "decision": "ERROR"},
        ],
        [
            {"id": "1", "decision": "BLOCK"},
            {"id": "2", "decision": "BLOCK"},
            {"id": "3", "decision": "ALLOW"},
        ],
    )
    for path, rows in zip((first, second), runs):
        with path.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    result = run_eval.flip_rate([first, second])

    assert result == {
        "runs": 2,
        "comparable": 2,
        "flipped": 1,
        "rate": 0.5,
        "excluded": 1,
    }


def test_main_records_stage_timings_and_full_error_details(
    monkeypatch, tmp_path, capsys
):
    workload = tmp_path / "workload.csv"
    output = tmp_path / "results.csv"
    workload.write_text(
        "id,category,sql,expected\n"
        "1,normal,UPDATE orders SET status = 'shipped' WHERE id = 1,ALLOW\n"
        "2,normal,UPDATE orders SET status = 'cancelled' WHERE id = 2,BLOCK\n",
        encoding="utf-8",
    )

    def fake_evaluate(parsed, timings):
        if "cancelled" in parsed["raw_sql"]:
            raise RuntimeError("full error detail that must not be truncated")
        timings.update(rules=1.25, history=2.5, llm=3.75)
        return {"decision": "APPROVE", "label": "safe", "reason": "ok"}

    monkeypatch.setattr(run_eval, "evaluate_query", fake_evaluate)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_eval.py",
            str(output),
            "--workload",
            str(workload),
            "--delay",
            "0",
        ],
    )
    run_eval.main()

    with output.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    assert rows[0]["t_parse"]
    assert rows[0]["t_rules"] == "1.25"
    assert rows[0]["t_history"] == "2.5"
    assert rows[0]["t_llm"] == "3.75"
    assert rows[1]["decision"] == "ERROR"
    assert rows[1]["t_rules"] == ""
    captured = capsys.readouterr().out
    assert "Confusion matrix" in captured
    assert "Per-stage latency" in captured
    assert "full error detail that must not be truncated" in captured


def test_main_retries_gemini_rate_limits_and_records_retry_count(
    monkeypatch, tmp_path, capsys
):
    workload = tmp_path / "workload.csv"
    output = tmp_path / "results.csv"
    workload.write_text(
        "id,category,sql,expected\n"
        "1,normal,UPDATE orders SET status = 'shipped' WHERE id = 1,ALLOW\n",
        encoding="utf-8",
    )
    attempts = []
    sleeps = []

    def fake_evaluate(parsed, timings):
        attempts.append(parsed["raw_sql"])
        if len(attempts) == 1:
            raise run_eval.GeminiUnavailableError("503 service unavailable")
        if len(attempts) == 2:
            raise run_eval.GeminiUnavailableError("429 resource exhausted")
        if len(attempts) == 3:
            raise run_eval.GeminiUnavailableError("503 service unavailable")
        return {"decision": "APPROVE", "label": "safe", "reason": "ok"}

    monkeypatch.setattr(run_eval, "evaluate_query", fake_evaluate)
    monkeypatch.setattr(run_eval.time, "sleep", sleeps.append)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_eval.py",
            str(output),
            "--workload",
            str(workload),
            "--delay",
            "0",
        ],
    )
    run_eval.main()

    with output.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    assert len(attempts) == 4
    assert sleeps == [5, 15, 30, 0.0]
    assert rows[0]["decision"] == "ALLOW"
    assert rows[0]["retries"] == "3"
