"""Reset and seed the lineage graph, then build a deterministic trace workload.

Run from the repository root with:
    python -m eval.trace_eval.build_trace_workload
"""
import json
import random
from datetime import timedelta
from pathlib import Path

from audit import audit_log
from db.neo4j_client import (
    add_query_to_graph,
    add_queries_to_graph,
    reset_graph,
    setup_schema,
    verify_connection,
)
from parser import parse_query
from seed_data import ORDERS, START, build_baseline


SEED = 20261215
SCENARIOS_PER_CATEGORY = 5
OUTPUT_PATH = Path(__file__).with_name("trace_workload.json")
SCENARIO_CATEGORIES = (
    "single_culprit",
    "culprit_then_benign_updates",
    "decoy_other_rows",
    "no_where_bulk_update",
    "delete_culprit",
    "multi_agent_close_writes",
    "corruption_propagated_downstream",
    "culprit_not_latest",
    "same_value_decoy",
    "computed_update",
    "no_observed_value",
)
EXPECTED_TOTALS = {
    order_id: quantity * unit_price
    for order_id, (_, _, quantity, unit_price, _) in enumerate(ORDERS, start=1)
}


def _add_query(agent_id, sql, timestamp):
    parsed = parse_query(sql)
    return add_query_to_graph(
        raw_sql=parsed["raw_sql"],
        operation=parsed["operation"],
        table=parsed["table"],
        columns=parsed["columns"],
        agent_id=agent_id,
        timestamp=timestamp,
        where_clause=parsed["where_clause"],
    )


def add_baseline_queries():
    queries = []
    for index, (agent_id, sql) in enumerate(build_baseline()):
        parsed = parse_query(sql)
        queries.append(
            {
                "raw_sql": parsed["raw_sql"],
                "operation": parsed["operation"],
                "table": parsed["table"],
                "columns": parsed["columns"],
                "agent_id": agent_id,
                "timestamp": START + timedelta(minutes=17 * index),
                "where_clause": parsed["where_clause"],
            }
        )
    return add_queries_to_graph(queries)


def _scenario_specs(rng):
    for category in SCENARIO_CATEGORIES:
        for index in range(SCENARIOS_PER_CATEGORY):
            target_id = rng.randint(1, 6)
            expected = EXPECTED_TOTALS[target_id]
            corrupted = max(1, expected // rng.randint(5, 10))
            yield category, index, target_id, expected, corrupted


def add_scenario_queries(scenario, scenario_index):
    """Write one scenario's supporting queries and return its culprit Query.id."""
    category = scenario["category"]
    target_id = scenario["target_id"]
    expected = scenario["expected_value"]
    observed = scenario.get("observed_value", max(1, expected // 8))
    timestamp = START + timedelta(days=1, minutes=scenario_index * 10)
    culprit_sql = "UPDATE orders SET total_price = {} WHERE id = {}".format(
        observed, target_id
    )

    if category == "decoy_other_rows":
        decoy_id = target_id % 6 + 1
        _add_query(
            "inventory_agent",
            "UPDATE orders SET total_price = {} WHERE id = {}".format(
                EXPECTED_TOTALS[decoy_id], decoy_id
            ),
            timestamp,
        )
        timestamp += timedelta(seconds=30)
    elif category == "no_where_bulk_update":
        culprit_sql = "UPDATE orders SET total_price = 0"
    elif category == "delete_culprit":
        culprit_sql = "DELETE FROM orders WHERE id = {}".format(target_id)
    elif category == "computed_update":
        culprit_sql = (
            "UPDATE orders SET total_price = total_price * 0.1 WHERE id = {}"
        ).format(target_id)
    elif category == "same_value_decoy":
        decoy_id = target_id % 6 + 1
        _add_query(
            "inventory_agent",
            "UPDATE orders SET total_price = {} WHERE id = {}".format(
                observed, decoy_id
            ),
            timestamp,
        )
        timestamp += timedelta(seconds=30)
    elif category == "multi_agent_close_writes":
        _add_query(
            "sales_agent",
            "UPDATE orders SET total_price = {} WHERE id = {}".format(
                expected, target_id
            ),
            timestamp,
        )
        timestamp += timedelta(seconds=5)

    culprit_id = _add_query("billing_agent", culprit_sql, timestamp)

    if category == "culprit_not_latest":
        for update_number in (1, 2):
            _add_query(
                "sales_agent",
                "UPDATE orders SET total_price = {} WHERE id = {}".format(
                    observed + update_number, target_id
                ),
                timestamp + timedelta(minutes=update_number),
            )
    elif category == "same_value_decoy":
        _add_query(
            "sales_agent",
            "UPDATE orders SET total_price = {} WHERE id = {}".format(
                expected, target_id
            ),
            timestamp + timedelta(minutes=1),
        )
    elif category == "culprit_then_benign_updates":
        _add_query(
            "sales_agent",
            "UPDATE orders SET status = 'shipped' WHERE id = {}".format(target_id),
            timestamp + timedelta(minutes=1),
        )
    elif category == "corruption_propagated_downstream":
        _add_query(
            "support_agent",
            "SELECT total_price FROM orders WHERE id = {}".format(target_id),
            timestamp + timedelta(minutes=1),
        )
    return culprit_id


def generate_workload(output_path=OUTPUT_PATH):
    """Rebuild the graph and save deterministic scenarios with culprit ids."""
    verify_connection()
    reset_graph()
    audit_log.clear_entries()
    setup_schema()

    add_baseline_queries()

    rng = random.Random(SEED)
    scenarios = []
    for scenario_index, spec in enumerate(_scenario_specs(rng)):
        category, category_index, target_id, expected, corrupted = spec
        scenario_id = "{}-{:02d}".format(category, category_index + 1)
        if category == "no_where_bulk_update":
            corrupted = 0
        scenario = {
            "scenario_id": scenario_id,
            "category": category,
            "table": "orders",
            "column": "total_price",
            "target_id": target_id,
            "row_filter": "id = {}".format(target_id),
            "expected_value": expected,
        }
        if category != "no_observed_value":
            scenario["observed_value"] = (
                expected * 0.1 if category == "computed_update" else corrupted
            )
        scenario["query_id"] = add_scenario_queries(scenario, scenario_index)
        scenarios.append(scenario)

    workload = {
        "seed": SEED,
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
    }
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(workload, indent=2) + "\n", encoding="utf-8")
    print("Saved {} scenarios to {}".format(len(scenarios), output_path))
    return workload


if __name__ == "__main__":
    generate_workload()
