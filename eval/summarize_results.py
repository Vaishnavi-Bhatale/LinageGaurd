"""Summarize one or more saved run_eval.py result CSVs."""
import argparse
import csv
import glob
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _expand_paths(patterns: list[str]) -> list[Path]:
    paths = []
    seen = set()
    for pattern in patterns:
        for match in sorted(glob.glob(pattern)):
            path = Path(match)
            resolved = path.resolve()
            if resolved not in seen:
                paths.append(path)
                seen.add(resolved)
    if not paths:
        raise FileNotFoundError("No result CSV files matched the supplied paths.")
    return paths


def _table_value(value: str) -> str:
    return value.replace("|", r"\|").replace("\r\n", "<br>").replace("\n", "<br>")


def write_summary(
    patterns: list[str],
    name: str,
    output_dir: str | Path = ROOT / "eval",
) -> Path:
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        raise ValueError("name must be a non-empty filename component.")

    paths = _expand_paths(patterns)
    required_columns = {"id", "category", "sql", "expected", "decision"}
    scored_rows = []
    excluded = 0
    metadata_by_id = {}
    wrong_runs_by_id = defaultdict(set)
    categories = defaultdict(lambda: [0, 0])

    for run_index, path in enumerate(paths):
        with path.open(encoding="utf-8-sig", newline="") as result_file:
            reader = csv.DictReader(result_file)
            missing = required_columns.difference(reader.fieldnames or [])
            if missing:
                raise ValueError(
                    "{} is missing required columns: {}".format(
                        path, ", ".join(sorted(missing))
                    )
                )

            seen_ids = set()
            for row in reader:
                query_id = (row.get("id") or "").strip()
                category = (row.get("category") or "").strip()
                sql = (row.get("sql") or "").strip()
                expected = (row.get("expected") or "").strip().upper()
                decision = (row.get("decision") or "").strip().upper()
                if not query_id:
                    raise ValueError("{} contains a row with an empty id.".format(path))
                if query_id in seen_ids:
                    raise ValueError(
                        "Duplicate query id {} in {}".format(query_id, path)
                    )
                seen_ids.add(query_id)
                if expected not in ("ALLOW", "BLOCK"):
                    raise ValueError(
                        "Invalid expected value {!r} for query {} in {}".format(
                            expected, query_id, path
                        )
                    )
                if decision not in ("ALLOW", "BLOCK", "ERROR"):
                    raise ValueError(
                        "Invalid decision value {!r} for query {} in {}".format(
                            decision, query_id, path
                        )
                    )

                metadata = (category, sql, expected)
                if query_id in metadata_by_id and metadata_by_id[query_id] != metadata:
                    raise ValueError(
                        "Inconsistent query metadata for id {} across result files.".format(
                            query_id
                        )
                    )
                metadata_by_id[query_id] = metadata

                if decision == "ERROR":
                    excluded += 1
                    continue

                scored_rows.append((expected, decision))
                categories[category][1] += 1
                if decision == expected:
                    categories[category][0] += 1
                else:
                    wrong_runs_by_id[query_id].add(run_index)

    tp = sum(expected == "BLOCK" and decision == "BLOCK" for expected, decision in scored_rows)
    fp = sum(expected == "ALLOW" and decision == "BLOCK" for expected, decision in scored_rows)
    tn = sum(expected == "ALLOW" and decision == "ALLOW" for expected, decision in scored_rows)
    fn = sum(expected == "BLOCK" and decision == "ALLOW" for expected, decision in scored_rows)
    total = len(scored_rows)

    def ratio(numerator: int, denominator: int) -> float:
        return numerator / denominator if denominator else 0.0

    lines = [
        "# Evaluation results: {}".format(name),
        "",
        "Runs: {}  ".format(len(paths)),
        "Valid query decisions used: {}  ".format(total),
        "ERROR rows excluded: {}".format(excluded),
        "",
        "## Pooled confusion matrix",
        "",
        "| TP | FP | TN | FN |",
        "| ---: | ---: | ---: | ---: |",
        "| {} | {} | {} | {} |".format(tp, fp, tn, fn),
        "",
        "| Precision | Recall | FPR | Accuracy |",
        "| ---: | ---: | ---: | ---: |",
        "| {:.3f} | {:.3f} | {:.3f} | {:.3f} |".format(
            ratio(tp, tp + fp),
            ratio(tp, tp + fn),
            ratio(fp, fp + tn),
            ratio(tp + tn, total),
        ),
        "",
        "## Per-category correct / total",
        "",
        "| Category | Correct / total |",
        "| --- | ---: |",
    ]
    for category, (correct, category_total) in sorted(categories.items()):
        lines.append(
            "| {} | {}/{} |".format(_table_value(category), correct, category_total)
        )

    lines.extend(
        [
            "",
            "## Queries misclassified in at least one run",
            "",
            "| ID | Category | SQL | Expected | Wrong in N of R runs |",
            "| --- | --- | --- | --- | ---: |",
        ]
    )
    wrong_ids = sorted(wrong_runs_by_id)
    if wrong_ids:
        for query_id in wrong_ids:
            category, sql, expected = metadata_by_id[query_id]
            lines.append(
                "| {} | {} | {} | {} | {} of {} runs |".format(
                    _table_value(query_id),
                    _table_value(category),
                    _table_value(sql),
                    expected,
                    len(wrong_runs_by_id[query_id]),
                    len(paths),
                )
            )
    else:
        lines.append("| None | | | | |")

    summary = "\n".join(lines) + "\n"
    output_path = Path(output_dir) / "summary_{}.md".format(name)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(summary, encoding="utf-8")
    print(summary, end="")
    print("Saved: {}".format(output_path))
    return output_path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_files", nargs="+", help="result CSV paths or glob patterns")
    parser.add_argument("--name", required=True, help="summary name used in the output filename")
    args = parser.parse_args(argv)
    write_summary(args.csv_files, args.name)


if __name__ == "__main__":
    main()
