"""Summarize audit decisions and human reviews without modifying audit.db."""
import sqlite3
from contextlib import closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = ROOT / "audit" / "audit.db"
DEFAULT_OUTPUT_PATH = ROOT / "eval" / "review_stats.md"


def collect_stats(db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, int]:
    database_uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(database_uri, uri=True)) as connection:
        row = connection.execute(
            """
            SELECT
                COUNT(*) AS total_entries,
                COALESCE(SUM(decision = 'APPROVE'), 0) AS approve_count,
                COALESCE(SUM(decision = 'BLOCK'), 0) AS block_count,
                COALESCE(SUM(review_status = 'pending'), 0) AS pending_count,
                COALESCE(SUM(review_status = 'approved'), 0) AS approved_count,
                COALESCE(SUM(review_status = 'rejected'), 0) AS rejected_count,
                COALESCE(SUM(review_status = 'not_required'), 0) AS not_required_count,
                COALESCE(SUM(
                    CASE
                        WHEN review_status IN ('approved', 'rejected')
                             AND human_override != 0
                        THEN 1 ELSE 0
                    END
                ), 0) AS human_override_count,
                COALESCE(SUM(
                    CASE
                        WHEN review_status IN ('approved', 'rejected')
                        THEN 1 ELSE 0
                    END
                ), 0) AS reviewed_count
            FROM audit_log
            """
        ).fetchone()

    return {
        "total_entries": row[0],
        "approve_count": row[1],
        "block_count": row[2],
        "pending_count": row[3],
        "approved_count": row[4],
        "rejected_count": row[5],
        "not_required_count": row[6],
        "human_override_count": row[7],
        "reviewed_count": row[8],
    }


def render_report(stats: dict[str, int]) -> str:
    reviewed_count = stats["reviewed_count"]
    override_rate: str
    if reviewed_count:
        override_rate = "{:.2%}".format(
            stats["human_override_count"] / reviewed_count
        )
    else:
        override_rate = "n/a"

    lines = [
        "# Audit review stats",
        "",
        "- Total entries: {}".format(stats["total_entries"]),
        "- APPROVE count: {}".format(stats["approve_count"]),
        "- BLOCK count: {}".format(stats["block_count"]),
        "",
        "| Review status | Count |",
        "| --- | ---: |",
        "| pending | {} |".format(stats["pending_count"]),
        "| approved | {} |".format(stats["approved_count"]),
        "| rejected | {} |".format(stats["rejected_count"]),
        "| not_required | {} |".format(stats["not_required_count"]),
        "",
        "- Human override rate among reviewed items: {} ({}/{})".format(
            override_rate,
            stats["human_override_count"],
            reviewed_count,
        ),
    ]
    return "\n".join(lines) + "\n"


def write_review_stats(
    db_path: str | Path = DEFAULT_DB_PATH,
    output_path: str | Path = DEFAULT_OUTPUT_PATH,
) -> Path:
    report_path = Path(output_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        render_report(collect_stats(db_path)),
        encoding="utf-8",
    )
    return report_path


if __name__ == "__main__":
    report_path = write_review_stats()
    print(report_path.read_text(encoding="utf-8"), end="")
