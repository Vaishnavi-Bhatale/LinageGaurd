import sqlite3

from eval.review_stats import collect_stats, render_report


def _create_audit_db(path):
    with sqlite3.connect(path) as connection:
        connection.execute(
            """
            CREATE TABLE audit_log (
                decision TEXT NOT NULL,
                review_status TEXT NOT NULL,
                human_override INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        connection.executemany(
            """
            INSERT INTO audit_log (decision, review_status, human_override)
            VALUES (?, ?, ?)
            """,
            [
                ("APPROVE", "not_required", 0),
                ("BLOCK", "pending", 0),
                ("BLOCK", "approved", 1),
                ("BLOCK", "rejected", 0),
            ],
        )


def test_collect_stats_counts_decisions_and_reviews_read_only(tmp_path):
    database = tmp_path / "audit.db"
    _create_audit_db(database)

    stats = collect_stats(database)

    assert stats == {
        "total_entries": 4,
        "approve_count": 1,
        "block_count": 3,
        "pending_count": 1,
        "approved_count": 1,
        "rejected_count": 1,
        "not_required_count": 1,
        "human_override_count": 1,
        "reviewed_count": 2,
    }
    assert "Human override rate among reviewed items: 50.00% (1/2)" in render_report(
        stats
    )
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 4


def test_render_report_handles_no_reviewed_entries():
    stats = {
        "total_entries": 0,
        "approve_count": 0,
        "block_count": 0,
        "pending_count": 0,
        "approved_count": 0,
        "rejected_count": 0,
        "not_required_count": 0,
        "human_override_count": 0,
        "reviewed_count": 0,
    }

    report = render_report(stats)

    assert "Human override rate among reviewed items: n/a (0/0)" in report
