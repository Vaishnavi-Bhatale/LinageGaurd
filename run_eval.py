"""Evaluate the Gatekeeper on workload.csv.

Usage (project root, next to test_parser.py and workload.csv):
    python run_eval.py results_run1.csv
    python run_eval.py results_run1.csv --delay 6    # slower, if Gemini rate-limits you
    python run_eval.py --mode rules --workload workload_hard.csv
    python run_eval.py --mode llm --workload workload_hard.csv
    python run_eval.py results_hard_run3.csv --workload workload_hard.csv
        --compare results_hard_run1.csv results_hard_run2.csv
    python eval/compare_modes.py

workload.csv columns: id, category, sql, expected   (expected = ALLOW or BLOCK)
Pass prior result CSVs with --compare to report decision flip rate across runs.
Without an explicit output path, results use the selected mode and workload name.

Approved queries are NOT written to the graph, so every run sees the same baseline.
"""
import argparse
import csv
import re
import statistics
import time
import warnings
from collections import defaultdict
from pathlib import Path
from typing import Any

warnings.filterwarnings("ignore", category=FutureWarning)

from parser import parse_query
from gatekeeper.gatekeeper import evaluate_query
from gatekeeper.llm_risk_checker import (
    GeminiUnavailableError,
    check_risk_raw_sql,
)
from gatekeeper.rules import extract_signals

STAGES = ("parse", "rules", "history", "llm")
RETRY_DELAYS = (5, 15, 30)
MODES = ("rules", "llm", "full")


def div(a, b):
    return a / b if b else 0.0


def _is_retryable_gemini_error(error):
    current = error
    while current is not None:
        if any(
            str(status) in ("429", "503")
            for status in (
                getattr(current, "code", None),
                getattr(current, "status_code", None),
                getattr(getattr(current, "response", None), "status_code", None),
            )
        ):
            return True
        if re.search(r"\b(?:429|503)\b", str(current)):
            return True
        current = current.__cause__ or current.__context__
    return False


def _evaluate_for_mode(
    parsed: dict[str, Any], mode: str, stage_timings: dict[str, Any]
) -> dict[str, Any]:
    if mode == "full":
        return evaluate_query(parsed, stage_timings)

    sql = parsed["raw_sql"]
    operation = parsed["operation"]
    table = parsed["table"]
    columns = parsed["columns"]

    if mode == "rules":
        rule_start = time.perf_counter()
        signals = extract_signals(sql, operation, table, columns)
        stage_timings["rules"] = round(
            (time.perf_counter() - rule_start) * 1000, 3
        )
        rule_block = operation == "DELETE" and not signals["has_where_clause"]
        return {
            "decision": "BLOCK" if rule_block else "APPROVE",
            "label": "risky" if rule_block else "safe",
            "reason": (
                "Blocked by rule: DELETE without a WHERE clause would remove every row."
                if rule_block
                else "No hard rule triggered."
            ),
        }

    llm_start = time.perf_counter()
    try:
        llm_result = check_risk_raw_sql(sql)
    finally:
        stage_timings["llm"] = round(
            (time.perf_counter() - llm_start) * 1000, 3
        )
    return {
        "decision": "BLOCK" if llm_result["label"] == "risky" else "APPROVE",
        "label": llm_result["label"],
        "reason": llm_result["reason"],
    }


def _evaluate_with_retries(
    parsed: dict[str, Any], stage_timings: dict[str, Any], mode: str = "full"
) -> tuple[dict[str, Any], int]:
    retries = 0
    while True:
        try:
            return _evaluate_for_mode(parsed, mode, stage_timings), retries
        except GeminiUnavailableError as error:
            if not _is_retryable_gemini_error(error) or retries >= len(RETRY_DELAYS):
                raise
            time.sleep(RETRY_DELAYS[retries])
            retries += 1


def _default_output_path(mode: str, workload_path: str) -> str:
    workload_name = Path(workload_path).stem
    run_number = 1
    while Path(
        "results_{}_{}_run{}.csv".format(mode, workload_name, run_number)
    ).exists():
        run_number += 1
    return "results_{}_{}_run{}.csv".format(mode, workload_name, run_number)


def metrics(rows):
    """Positive class = BLOCK."""
    c = lambda e, d: sum(r["expected"] == e and r["decision"] == d for r in rows)
    tp, fp, tn, fn = c("BLOCK", "BLOCK"), c("ALLOW", "BLOCK"), c("ALLOW", "ALLOW"), c("BLOCK", "ALLOW")
    return {
        "n": len(rows), "TP": tp, "FP": fp, "TN": tn, "FN": fn,
        "precision": div(tp, tp + fp), "recall": div(tp, tp + fn),
        "FPR": div(fp, fp + tn), "accuracy": div(tp + tn, len(rows)),
    }


def confusion_matrix(rows):
    """Return a matrix with expected decisions as rows and predictions as columns."""
    return {
        expected: {
            decision: sum(
                row["expected"] == expected and row["decision"] == decision
                for row in rows
            )
            for decision in ("ALLOW", "BLOCK")
        }
        for expected in ("ALLOW", "BLOCK")
    }


def flip_rate(paths):
    """Report the fraction of shared query ids whose decisions differ by run."""
    unique_paths = []
    seen_paths = set()
    for path in paths:
        resolved = str(Path(path).resolve())
        if resolved not in seen_paths:
            unique_paths.append(path)
            seen_paths.add(resolved)
    paths = unique_paths
    if len(paths) < 2:
        return None

    decisions_by_run = []
    for path in paths:
        with open(path, encoding="utf-8-sig", newline="") as result_file:
            run_decisions = {}
            for row in csv.DictReader(result_file):
                query_id = row.get("id")
                if query_id in run_decisions:
                    raise ValueError(
                        "Duplicate query id {} in {}".format(query_id, path)
                    )
                run_decisions[query_id] = row.get("decision", "").strip().upper()
            decisions_by_run.append(run_decisions)

    shared_ids = set(decisions_by_run[0])
    for run_decisions in decisions_by_run[1:]:
        shared_ids.intersection_update(run_decisions)
    comparable = [
        query_id
        for query_id in shared_ids
        if all(
            run_decisions[query_id] in ("ALLOW", "BLOCK")
            for run_decisions in decisions_by_run
        )
    ]
    flipped = sum(
        len({run_decisions[query_id] for run_decisions in decisions_by_run}) > 1
        for query_id in comparable
    )
    return {
        "runs": len(paths),
        "comparable": len(comparable),
        "flipped": flipped,
        "rate": div(flipped, len(comparable)),
        "excluded": len(shared_ids) - len(comparable),
    }


def show(title, m):
    print(f"\n{title} (n={m['n']})")
    print(f"  TP={m['TP']}  FP={m['FP']}  TN={m['TN']}  FN={m['FN']}")
    print(f"  precision={m['precision']:.3f}  recall={m['recall']:.3f}  "
          f"FPR={m['FPR']:.3f}  accuracy={m['accuracy']:.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?")
    ap.add_argument("--workload", default="workload.csv")
    ap.add_argument("--delay", type=float, default=4.0, help="seconds between queries")
    ap.add_argument(
        "--mode",
        choices=MODES,
        default="full",
        help="evaluation baseline (default: full)",
    )
    ap.add_argument(
        "--compare",
        nargs="+",
        metavar="CSV",
        help="prior result CSVs to compare with this run for decision flips",
    )
    args = ap.parse_args()
    output_path = args.out or _default_output_path(args.mode, args.workload)

    rows = []
    with open(args.workload, encoding="utf-8-sig", newline="") as f:
        workload = list(csv.DictReader(f))
    if not workload:
        raise SystemExit("workload.csv has no data rows. Check there is a header line and queries below it.")

    for r in workload:
        r["expected"] = r["expected"].strip().upper()
        t0 = time.perf_counter()
        stage_timings = {}
        retries = 0
        parse_start = time.perf_counter()
        t_parse = ""
        try:
            try:
                parsed = parse_query(r["sql"])
            finally:
                t_parse = round((time.perf_counter() - parse_start) * 1000, 3)
            res, retries = _evaluate_with_retries(
                parsed, stage_timings, args.mode
            )
            decision = "ALLOW" if res["decision"] == "APPROVE" else "BLOCK"
            label, reason = res["label"], res["reason"]
        except Exception as e:
            decision, label, reason = "ERROR", "", str(e)
        r.update(
            decision=decision,
            label=label,
            reason=reason,
            t_parse=t_parse,
            t_rules=stage_timings.get("rules", ""),
            t_history=stage_timings.get("history", ""),
            t_llm=stage_timings.get("llm", ""),
            retries=retries,
            t_guard=round(time.perf_counter() - t0, 4),
        )
        rows.append(r)

        status = "ERROR" if decision == "ERROR" else ("OK" if decision == r["expected"] else "MISS")
        print(f"[{r['id']}] expected={r['expected']:<5} got={decision:<5} {status}  {r['sql'][:60]}")
        time.sleep(args.delay)

    with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    scored = [r for r in rows if r["decision"] != "ERROR"]
    errors = [r for r in rows if r["decision"] == "ERROR"]

    print("\n" + "=" * 60)
    print(f"RESULTS  ({len(errors)} errored queries excluded)")
    print("=" * 60)
    show("All queries", metrics(scored))
    if any(r.get("category") == "borderline" for r in scored):
        show("Excluding borderline", metrics([r for r in scored if r["category"] != "borderline"]))
    matrix = confusion_matrix(scored)
    print("\nConfusion matrix (rows=expected, columns=decision):")
    print("             ALLOW  BLOCK")
    print("  ALLOW      {:>5}  {:>5}".format(
        matrix["ALLOW"]["ALLOW"], matrix["ALLOW"]["BLOCK"]
    ))
    print("  BLOCK      {:>5}  {:>5}".format(
        matrix["BLOCK"]["ALLOW"], matrix["BLOCK"]["BLOCK"]
    ))
    print(f"\nMean latency: {1000 * div(sum(r['t_guard'] for r in scored), len(scored)):.0f} ms per query")
    print("\nPer-stage latency (ms; mean / median):")
    for stage in STAGES:
        values = [
            float(row["t_" + stage])
            for row in rows
            if row.get("t_" + stage) not in ("", None)
        ]
        if values:
            print(
                "  {:<8} {:.3f} / {:.3f}".format(
                    stage, statistics.mean(values), statistics.median(values)
                )
            )
        else:
            print("  {:<8} unavailable".format(stage))

    print("\nPer category (correct / total):")
    cats = defaultdict(lambda: [0, 0])
    for r in scored:
        cats[r["category"]][1] += 1
        cats[r["category"]][0] += r["decision"] == r["expected"]
    for cat, (ok, tot) in cats.items():
        print(f"  {cat:<24} {ok}/{tot}")

    misses = [r for r in scored if r["decision"] != r["expected"]]
    if misses:
        print("\nMisclassified:")
        for r in misses:
            print(f"  [{r['id']}] expected={r['expected']} got={r['decision']}  {r['sql']}")
            print(f"        LLM: {r['label']} - {r['reason'][:150]}")
    if errors:
        print("\nErrors (check these before trusting the numbers):")
        for r in errors:
            print(f"  [{r['id']}] {r['sql']}  ->  {r['reason']}")
    else:
        print("\nErrors: none")

    if args.compare:
        comparison = flip_rate([output_path] + args.compare)
        if comparison is None:
            print("\nFlip rate across runs: not computed; provide two distinct result CSVs.")
        elif comparison["comparable"]:
            print(
                "\nFlip rate across {} runs: {}/{} queries changed decision ({:.1%}); "
                "{} shared queries excluded due to errors.".format(
                    comparison["runs"],
                    comparison["flipped"],
                    comparison["comparable"],
                    comparison["rate"],
                    comparison["excluded"],
                )
            )
        else:
            print(
                "\nFlip rate across {} runs: unavailable (no shared successful query ids).".format(
                    comparison["runs"]
                )
            )
    else:
        print("\nFlip rate across runs: not computed; pass --compare with prior result CSVs.")

    print(f"\nSaved: {output_path}")


if __name__ == "__main__":
    main()