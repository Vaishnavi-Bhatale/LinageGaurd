"""Evaluate corruption tracing against the deterministic trace workload.

Run from the repository root with:
    python -m eval.trace_eval.run_trace_eval
Use --limit 3 to exercise the first three scenarios.
"""
import argparse
import csv
import json
import statistics
import time
from pathlib import Path

from audit import audit_log
from db.neo4j_client import (
    reset_graph,
    setup_schema,
    verify_connection,
)
from eval.trace_eval import build_trace_workload
from tracer.tracer import trace_corruption


ROOT = Path(__file__).parent
WORKLOAD_PATH = ROOT / "trace_workload.json"
ABLATIONS = (
    ("recency only", ("recency",)),
    ("+ value", ("recency", "value")),
    ("+ anomaly", ("recency", "value", "anomaly")),
    ("+ risk / full", ("recency", "value", "anomaly", "risk")),
)
CSV_FIELDS = (
    "run",
    "scenario_id",
    "category",
    "signals",
    "ground_truth_query_id",
    "ground_truth_rank",
    "top_1",
    "top_3",
    "reciprocal_rank",
    "latency_ms",
)


def rebuild_graph_for_scenario(scenario, scenario_index):
    """Reset and reconstruct the seeded baseline plus this scenario only."""
    reset_graph()
    audit_log.clear_entries()
    setup_schema()
    build_trace_workload.add_baseline_queries()
    persisted_culprit_id = build_trace_workload.add_scenario_queries(
        scenario, scenario_index
    )
    if persisted_culprit_id != scenario["query_id"]:
        raise RuntimeError(
            "Ground-truth Query.id mismatch for {}: workload has {}, graph has {}".format(
                scenario["scenario_id"], scenario["query_id"], persisted_culprit_id
            )
        )


def _ground_truth_rank(candidates, query_id):
    for rank, candidate in enumerate(candidates, start=1):
        if candidate.get("query_id") == query_id:
            return rank
    return None


def _evaluate_scenario(scenario, run_number):
    rows = []
    for label, signals in ABLATIONS:
        started = time.perf_counter()
        trace_args = {
            "table": scenario["table"],
            "column": scenario["column"],
            "row_filter": scenario["row_filter"],
            "expected_value": scenario["expected_value"],
            "top_k": 10000,
            "signals": signals,
        }
        if "observed_value" in scenario:
            trace_args["observed_value"] = scenario["observed_value"]
        result = trace_corruption(**trace_args)
        latency_ms = result.get("timings_ms", {}).get(
            "total", (time.perf_counter() - started) * 1000
        )
        rank = _ground_truth_rank(
            result["candidates"], scenario["query_id"]
        )
        rows.append(
            {
                "run": run_number,
                "scenario_id": scenario["scenario_id"],
                "category": scenario["category"],
                "signals": label,
                "ground_truth_query_id": scenario["query_id"],
                "ground_truth_rank": rank,
                "top_1": int(rank == 1),
                "top_3": int(rank is not None and rank <= 3),
                "reciprocal_rank": 1 / rank if rank is not None else 0,
                "latency_ms": round(latency_ms, 3),
            }
        )
    return rows


def calculate_metrics(rows):
    """Calculate ranking and latency metrics for real evaluation result rows."""
    ranks = [row["ground_truth_rank"] for row in rows]
    ranks = [int(rank) for rank in ranks if rank not in (None, "")]
    count = len(rows)
    return {
        "n": count,
        "top_1": (
            sum(int(row["top_1"]) for row in rows) / count if count else 0.0
        ),
        "top_3": (
            sum(int(row["top_3"]) for row in rows) / count if count else 0.0
        ),
        "mrr": (
            sum(1 / int(row["ground_truth_rank"]) for row in rows
                if row["ground_truth_rank"] not in (None, ""))
            / count
            if count
            else 0.0
        ),
        "mean_latency_ms": (
            statistics.mean(float(row["latency_ms"]) for row in rows)
            if count
            else 0.0
        ),
        "median_latency_ms": (
            statistics.median(float(row["latency_ms"]) for row in rows)
            if count
            else 0.0
        ),
        "found": len(ranks),
    }


def _format_metrics(metrics):
    return (
        "{:.3f} | {:.3f} | {:.3f} | {:.3f} | {:.3f}".format(
            metrics["top_1"],
            metrics["top_3"],
            metrics["mrr"],
            metrics["mean_latency_ms"],
            metrics["median_latency_ms"],
        )
    )


def write_summary(rows, output_path):
    lines = [
        "# Trace evaluation summary",
        "",
        "Metrics are aggregated from the three completed graph-backed runs. Ranking metrics are proportions.",
        "",
        "| Signal set | N | Top-1 | Top-3 | MRR | Mean latency (ms) | Median latency (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, _ in ABLATIONS:
        metrics = calculate_metrics([row for row in rows if row["signals"] == label])
        lines.append(
            "| {} | {} | {} |".format(
                label,
                metrics["n"],
                _format_metrics(metrics),
            )
        )

    lines.extend(
        [
            "",
            "## Per-category breakdown",
            "",
            "| Category | Signal set | N | Top-1 | Top-3 | MRR | Mean latency (ms) | Median latency (ms) |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    categories = sorted(
        set(build_trace_workload.SCENARIO_CATEGORIES)
        | {row["category"] for row in rows}
    )
    for category in categories:
        for label, _ in ABLATIONS:
            metrics = calculate_metrics(
                [
                    row
                    for row in rows
                    if row["category"] == category and row["signals"] == label
                ]
            )
            lines.append(
                "| {} | {} | {} | {} |".format(
                    category,
                    label,
                    metrics["n"],
                    _format_metrics(metrics),
                )
            )

    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_evaluation(workload_path=WORKLOAD_PATH, limit=None):
    workload = json.loads(Path(workload_path).read_text(encoding="utf-8"))
    scenarios = workload["scenarios"]
    if limit is not None:
        scenarios = scenarios[:limit]
    if not scenarios:
        raise ValueError("The trace workload contains no scenarios to evaluate")

    verify_connection()
    all_rows = []
    csv_paths = []
    for run_number in range(1, 4):
        run_rows = []
        for scenario_index, scenario in enumerate(scenarios):
            rebuild_graph_for_scenario(scenario, scenario_index)
            run_rows.extend(_evaluate_scenario(scenario, run_number))

        csv_path = ROOT / "results_trace_run{}.csv".format(run_number)
        with csv_path.open("w", encoding="utf-8", newline="") as output_file:
            writer = csv.DictWriter(output_file, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(run_rows)
        csv_paths.append(csv_path)
        all_rows.extend(run_rows)
        print("Saved {} rows to {}".format(len(run_rows), csv_path))

    persisted_rows = []
    for csv_path in csv_paths:
        with csv_path.open(encoding="utf-8", newline="") as input_file:
            persisted_rows.extend(csv.DictReader(input_file))

    summary_path = ROOT / "summary.md"
    write_summary(persisted_rows, summary_path)
    print("Saved summary to {}".format(summary_path))
    return all_rows


def main(argv=None):
    argument_parser = argparse.ArgumentParser()
    argument_parser.add_argument(
        "--limit",
        type=int,
        help="evaluate only the first N scenarios (for example, --limit 3)",
    )
    argument_parser.add_argument(
        "--workload",
        type=Path,
        default=WORKLOAD_PATH,
        help="path to trace_workload.json",
    )
    args = argument_parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        argument_parser.error("--limit must be at least 1")
    run_evaluation(args.workload, args.limit)


if __name__ == "__main__":
    main()
