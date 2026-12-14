"""Evaluate the Gatekeeper on workload.csv.

Usage (project root, next to test_parser.py and workload.csv):
    python run_eval.py results_run1.csv
    python run_eval.py results_run1.csv --delay 6    # slower, if Gemini rate-limits you

workload.csv columns: id, category, sql, expected   (expected = ALLOW or BLOCK)

Approved queries are NOT written to the graph, so every run sees the same baseline.
"""
import argparse
import csv
import time
import warnings
from collections import defaultdict

warnings.filterwarnings("ignore", category=FutureWarning)

from parser import parse_query
from gatekeeper.gatekeeper import evaluate_query


def div(a, b):
    return a / b if b else 0.0


def metrics(rows):
    """Positive class = BLOCK."""
    c = lambda e, d: sum(r["expected"] == e and r["decision"] == d for r in rows)
    tp, fp, tn, fn = c("BLOCK", "BLOCK"), c("ALLOW", "BLOCK"), c("ALLOW", "ALLOW"), c("BLOCK", "ALLOW")
    return {
        "n": len(rows), "TP": tp, "FP": fp, "TN": tn, "FN": fn,
        "precision": div(tp, tp + fp), "recall": div(tp, tp + fn),
        "FPR": div(fp, fp + tn), "accuracy": div(tp + tn, len(rows)),
    }


def show(title, m):
    print(f"\n{title} (n={m['n']})")
    print(f"  TP={m['TP']}  FP={m['FP']}  TN={m['TN']}  FN={m['FN']}")
    print(f"  precision={m['precision']:.3f}  recall={m['recall']:.3f}  "
          f"FPR={m['FPR']:.3f}  accuracy={m['accuracy']:.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="results.csv")
    ap.add_argument("--workload", default="workload.csv")
    ap.add_argument("--delay", type=float, default=4.0, help="seconds between queries")
    args = ap.parse_args()

    rows = []
    with open(args.workload, encoding="utf-8-sig", newline="") as f:
        workload = list(csv.DictReader(f))
    if not workload:
        raise SystemExit("workload.csv has no data rows. Check there is a header line and queries below it.")

    for r in workload:
        r["expected"] = r["expected"].strip().upper()
        t0 = time.perf_counter()
        try:
            res = evaluate_query(parse_query(r["sql"]))
            decision = "ALLOW" if res["decision"] == "APPROVE" else "BLOCK"
            label, reason = res["label"], res["reason"]
        except Exception as e:
            decision, label, reason = "ERROR", "", str(e)
        r.update(decision=decision, label=label, reason=reason,
                 t_guard=round(time.perf_counter() - t0, 4))
        rows.append(r)

        status = "ERROR" if decision == "ERROR" else ("OK" if decision == r["expected"] else "MISS")
        print(f"[{r['id']}] expected={r['expected']:<5} got={decision:<5} {status}  {r['sql'][:60]}")
        time.sleep(args.delay)

    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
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
    print(f"\nMean latency: {1000 * div(sum(r['t_guard'] for r in scored), len(scored)):.0f} ms per query")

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
            print(f"  [{r['id']}] {r['sql']}  ->  {r['reason'][:150]}")

    print(f"\nSaved: {args.out}")


if __name__ == "__main__":
    main()