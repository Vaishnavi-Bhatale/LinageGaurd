import run_eval
from gatekeeper import llm_risk_checker


def test_rules_mode_extracts_signals_and_only_blocks_delete_without_where(monkeypatch):
    calls = []

    def extract_signals(sql, operation, table, columns):
        calls.append((sql, operation, table, columns))
        return {"has_where_clause": operation != "DELETE"}

    monkeypatch.setattr(run_eval, "extract_signals", extract_signals)
    monkeypatch.setattr(
        run_eval,
        "evaluate_query",
        lambda *args: (_ for _ in ()).throw(AssertionError("full evaluator called")),
    )
    monkeypatch.setattr(
        run_eval,
        "check_risk_raw_sql",
        lambda *args: (_ for _ in ()).throw(AssertionError("LLM called")),
    )

    result = run_eval._evaluate_for_mode(
        {
            "raw_sql": "DELETE FROM orders",
            "operation": "DELETE",
            "table": "orders",
            "columns": [],
        },
        "rules",
        {},
    )

    assert calls == [("DELETE FROM orders", "DELETE", "orders", [])]
    assert result["decision"] == "BLOCK"
    assert result["label"] == "risky"


def test_llm_mode_passes_raw_sql_only(monkeypatch):
    calls = []

    def check_risk_raw_sql(sql):
        calls.append(sql)
        return {"label": "risky", "reason": "risk"}

    monkeypatch.setattr(run_eval, "check_risk_raw_sql", check_risk_raw_sql)
    monkeypatch.setattr(
        run_eval,
        "extract_signals",
        lambda *args: (_ for _ in ()).throw(AssertionError("signals extracted")),
    )
    monkeypatch.setattr(
        run_eval,
        "evaluate_query",
        lambda *args: (_ for _ in ()).throw(AssertionError("full evaluator called")),
    )
    timings = {}
    result = run_eval._evaluate_for_mode(
        {
            "raw_sql": "UPDATE orders SET total = 0 WHERE id = 1",
            "operation": "UPDATE",
            "table": "orders",
            "columns": ["total"],
        },
        "llm",
        timings,
    )

    assert calls == ["UPDATE orders SET total = 0 WHERE id = 1"]
    assert result["decision"] == "BLOCK"
    assert timings["llm"] >= 0


def test_raw_sql_checker_prompt_contains_no_history_or_signals(monkeypatch):
    prompts = []

    def generate_content(prompt):
        prompts.append(prompt)
        return "LABEL: safe\nREASON: Query is scoped."

    monkeypatch.setattr(llm_risk_checker, "_generate_content", generate_content)
    sql = "UPDATE orders SET status = 'shipped' WHERE id = 1"

    result = llm_risk_checker.check_risk_raw_sql(sql)

    assert result == {"label": "safe", "reason": "Query is scoped."}
    assert len(prompts) == 1
    assert sql in prompts[0]
    assert "Rule-based signals" not in prompts[0]
    assert "Past history" not in prompts[0]


def test_default_output_path_uses_next_mode_workload_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "results_rules_workload_small_run1.csv").touch()

    assert (
        run_eval._default_output_path("rules", "workload_small.csv")
        == "results_rules_workload_small_run2.csv"
    )
