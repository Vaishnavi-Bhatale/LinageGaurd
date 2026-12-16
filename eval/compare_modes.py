"""Compare saved mode evaluation CSVs and write eval/mode_comparison.md."""
import csv
import re
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RESULT_PATTERN = re.compile(
    r"^results_(rules|llm|full)_(.+)_run\d+\.csv$"
)


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _summarize(rows: list[dict[str, str]]) -> dict[str, Any]:
    scored = [
        row for row in rows
        if row.get("decision", "").strip().upper() in ("ALLOW", "BLOCK")
        and row.get("expected", "").strip().upper() in ("ALLOW", "BLOCK")
    ]
    tp = sum(
        row["expected"].strip().upper() == "BLOCK"
        and row["decision"].strip().upper() == "BLOCK"
        for row in scored
    )
    fp = sum(
        row["expected"].strip().upper() == "ALLOW"
        and row["decision"].strip().upper() == "BLOCK"
        for row in scored
    )
    tn = sum(
        row["expected"].strip().upper() == "ALLOW"
        and row["decision"].strip().upper() == "ALLOW"
        for row in scored
    )
    fn = sum(
        row["expected"].strip().upper() == "BLOCK"
        and row["decision"].strip().upper() == "ALLOW"
        for row in scored
    )
    latencies = [
        float(row["t_guard"]) * 1000
        for row in rows
        if row.get("t_guard", "").strip()
    ]
    return {
        "query_decisions": len(scored),
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "fpr": _ratio(fp, fp + tn),
        "accuracy": _ratio(tp + tn, len(scored)),
        "latency": statistics.mean(latencies) if latencies else None,
    }


def write_comparison(
    results_dir: str | Path = ROOT,
    output_path: str | Path | None = None,
) -> Path:
    results_dir = Path(results_dir)
    output_path = Path(output_path or ROOT / "eval" / "mode_comparison.md")
    grouped_rows = defaultdict(list)
    grouped_runs = defaultdict(int)
    for path in sorted(results_dir.glob("results_*_run*.csv")):
        match = RESULT_PATTERN.match(path.name)
        if not match:
            continue
        mode, workload = match.groups()
        with path.open(encoding="utf-8-sig", newline="") as result_file:
            grouped_rows[(mode, workload)].extend(csv.DictReader(result_file))
        grouped_runs[(mode, workload)] += 1

    if not grouped_rows:
        raise FileNotFoundError(
            "No results_{rules|llm|full}_{workload}_runN.csv files found in {}".format(
                results_dir
            )
        )

    lines = [
        "# Mode comparison",
        "",
        "Metrics are pooled across runs: valid query decisions from all runs are combined before calculating each metric.",
        "",
        "| Mode | Workload | Runs | Query decisions used | Precision | Recall | FPR | Accuracy | Mean latency (ms) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (mode, workload), rows in sorted(grouped_rows.items()):
        summary = _summarize(rows)
        latency = (
            "{:.3f}".format(summary["latency"])
            if summary["latency"] is not None
            else "n/a"
        )
        lines.append(
            "| {} | {} | {} | {} | {:.3f} | {:.3f} | {:.3f} | {:.3f} | {} |".format(
                mode,
                workload,
                grouped_runs[(mode, workload)],
                summary["query_decisions"],
                summary["precision"],
                summary["recall"],
                summary["fpr"],
                summary["accuracy"],
                latency,
            )
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


if __name__ == "__main__":
    print("Saved comparison to {}".format(write_comparison()))
