"""Command-line entry point for corruption tracing."""

import argparse
from datetime import datetime, timezone

from tracer.tracer import trace_corruption


def _parse_value(value: str):
    lowered = value.lower()
    if lowered == "null":
        return None
    if lowered in ("true", "false"):
        return lowered == "true"
    try:
        return int(value)
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return value


def _parse_row_filter(value: str | None):
    if value is None:
        return None
    return value


def _format_timestamp(value):
    if value is None:
        return "unknown time"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return str(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _format_sql(value):
    return " ".join(str(value or "").split())


def main():
    parser = argparse.ArgumentParser(description="Trace a corrupted database value")
    parser.add_argument("--table", required=True)
    parser.add_argument("--column", required=True)
    parser.add_argument("--row", help="Row predicate, for example id=1")
    parser.add_argument("--observed")
    parser.add_argument("--expected")
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()

    result = trace_corruption(
        table=args.table,
        column=args.column,
        row_filter=_parse_row_filter(args.row),
        observed_value=_parse_value(args.observed) if args.observed is not None else None,
        expected_value=_parse_value(args.expected) if args.expected is not None else None,
        top_k=args.top_k,
    )
    target = result["target"]
    print(
        "Target: {table}.{column} row={row} observed={observed} expected={expected}".format(
            table=target["table"],
            column=target["column"],
            row=target["row_filter"],
            observed=target["observed_value"],
            expected=target["expected_value"],
        )
    )
    print("Ranked candidates:")
    print("rank\tscore\tagent\ttime\tSQL")
    for candidate in result["candidates"]:
        print(
            "{rank}\t{score:.3f}\t{agent}\t{timestamp}\t{sql}".format(
                rank=candidate["rank"],
                score=candidate["score"],
                agent=candidate.get("agent_id") or "unknown",
                timestamp=_format_timestamp(candidate.get("timestamp")),
                sql=_format_sql(candidate.get("raw_sql")),
            )
        )

    root = result["root_cause"]
    print("Root-cause reasons:")
    if root is None or not root["reasons"]:
        print("  none")
    else:
        for reason in root["reasons"]:
            print("  - {}".format(reason))

    print("Downstream impact:")
    if not result["propagation"]:
        print("  none found")
    for item in result["propagation"]:
        print(
            "  [{label}] {agent} -> {query} -> {timestamp}".format(
                label=item["label"],
                agent=item.get("agent_id") or "unknown",
                query=_format_sql(item.get("raw_sql")) or item.get("query_id"),
                timestamp=_format_timestamp(item.get("timestamp")),
            )
        )
    print("timings_ms:")
    for name, duration in result["timings_ms"].items():
        print("  {}: {:.3f}".format(name, duration))


if __name__ == "__main__":
    main()
