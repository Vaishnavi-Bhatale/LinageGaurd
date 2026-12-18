"""Rank likely writers responsible for a corrupted column value."""

from datetime import datetime
import math
import time
from typing import Any, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from gatekeeper.rules import extract_signals


WEIGHTS = {
    "value": 0.45,
    "recency": 0.20,
    "anomaly": 0.20,
    "risk": 0.15,
}
DEFAULT_SIGNALS = ("recency", "value", "anomaly", "risk")


def get_column_writers(table: str, column: str) -> list[dict[str, Any]]:
    from db.neo4j_client import get_column_writers as fetch

    return fetch(table, column)


def get_column_readers(
    table: str, column: str, after_timestamp: Any, agent_id: str | None
) -> list[dict[str, Any]]:
    from db.neo4j_client import get_column_readers as fetch

    return fetch(table, column, after_timestamp, agent_id)


def get_table_history(table: str, limit: int = 100) -> list[dict[str, Any]]:
    from db.neo4j_client import get_table_history as fetch

    return fetch(table, limit)


def get_audit_entries(query_id: str) -> list[dict[str, Any]]:
    from audit.audit_log import get_entries

    return get_entries(query_id=query_id)


def _literal_value(expression: exp.Expression) -> Any:
    if isinstance(expression, exp.Literal):
        if expression.is_string:
            return expression.this
        if expression.is_number:
            try:
                return int(expression.this)
            except ValueError:
                return float(expression.this)
    if isinstance(expression, exp.Boolean):
        return expression.this
    if isinstance(expression, exp.Null):
        return None
    return None


def _is_literal(expression: exp.Expression) -> bool:
    return isinstance(expression, (exp.Literal, exp.Boolean, exp.Null))


def _extract_equalities(expression: exp.Expression) -> dict[str, Any]:
    if isinstance(expression, exp.And):
        return {
            **_extract_equalities(expression.left),
            **_extract_equalities(expression.right),
        }
    if isinstance(expression, exp.EQ):
        if isinstance(expression.left, exp.Column) and _is_literal(expression.right):
            return {expression.left.name.lower(): _literal_value(expression.right)}
        if isinstance(expression.right, exp.Column) and _is_literal(expression.left):
            return {expression.right.name.lower(): _literal_value(expression.left)}
    return {}


def _parse_row_filter(row_filter: str | Mapping[str, Any] | None) -> dict[str, Any]:
    if row_filter is None:
        return {}
    if isinstance(row_filter, Mapping):
        return {str(key).lower(): value for key, value in row_filter.items()}

    try:
        parsed = sqlglot.parse_one("SELECT 1 WHERE " + row_filter)
    except ParseError as error:
        raise ValueError("Invalid row filter: {}".format(row_filter)) from error
    where = parsed.args.get("where")
    if where is None:
        raise ValueError("Row filter must contain a predicate")
    equalities = _extract_equalities(where.this)
    if not equalities:
        raise ValueError("Row filter must include simple equality predicates")
    return equalities


def _timestamp_key(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed.timestamp()


def _ordered_writers(writers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    indexed = list(enumerate(writers))
    indexed.sort(
        key=lambda item: (
            _timestamp_key(item[1].get("timestamp")) is not None,
            _timestamp_key(item[1].get("timestamp"))
            if _timestamp_key(item[1].get("timestamp")) is not None
            else -item[0],
        ),
        reverse=True,
    )
    return [dict(row) for _, row in indexed]


def _row_filter_match(
    candidate: Mapping[str, Any], row_filter: Mapping[str, Any]
) -> tuple[bool, bool]:
    if not row_filter:
        return True, False
    raw_sql = candidate.get("raw_sql")
    if not raw_sql and not candidate.get("where_clause"):
        return True, str(candidate.get("operation") or "").upper() == "INSERT"
    if not raw_sql:
        try:
            parsed = sqlglot.parse_one(
                "SELECT 1 WHERE {}".format(candidate["where_clause"])
            )
        except ParseError:
            return True, True
    else:
        try:
            parsed = sqlglot.parse_one(raw_sql)
        except ParseError:
            return True, True

    if isinstance(parsed, exp.Insert):
        schema = parsed.args.get("this")
        values = parsed.args.get("expression")
        if not isinstance(schema, exp.Schema) or not isinstance(values, exp.Values):
            return True, True

        columns = [item.name.lower() for item in schema.expressions]
        filter_indexes = {
            key: columns.index(key) for key in row_filter if key in columns
        }
        if len(filter_indexes) < len(row_filter):
            uncertain_columns = set(row_filter).difference(filter_indexes)
        else:
            uncertain_columns = set()

        possible_rows = []
        for row in values.expressions:
            if not isinstance(row, exp.Tuple):
                return True, True
            row_matches = True
            row_uncertain = bool(uncertain_columns)
            for key, index in filter_indexes.items():
                if index >= len(row.expressions):
                    row_uncertain = True
                    continue
                value = row.expressions[index]
                if not _is_literal(value):
                    row_uncertain = True
                elif not _values_equal(_literal_value(value), row_filter[key]):
                    row_matches = False
                    break
            if row_matches:
                possible_rows.append(row_uncertain)
        if not possible_rows:
            return False, False
        return True, not any(not uncertain for uncertain in possible_rows)

    where = parsed.args.get("where")
    if where is None:
        if not raw_sql and candidate.get("where_clause"):
            return True, True
        return True, False

    equalities = _extract_equalities(where.this)
    compared = set(equalities).intersection(row_filter)
    if any(equalities[key] != row_filter[key] for key in compared):
        return False, False
    return True, not compared


def _has_other_column_access(
    query: Mapping[str, Any], corrupted_column: str
) -> bool:
    accessed = query.get("column_access")
    if accessed is not None:
        for item in accessed:
            name = item.get("column") if isinstance(item, Mapping) else item
            access = item.get("access") if isinstance(item, Mapping) else None
            if access and access.upper() not in ("READS", "MODIFIES"):
                continue
            if name and str(name).split(".")[-1].lower() != corrupted_column.lower():
                return True
        return False

    columns = query.get("columns")
    if columns is not None:
        return any(
            str(name).split(".")[-1].lower() != corrupted_column.lower()
            for name in columns
        )

    raw_sql = query.get("raw_sql")
    if not raw_sql:
        return False
    try:
        parsed = sqlglot.parse_one(raw_sql)
    except ParseError:
        return False

    if isinstance(parsed, exp.Select):
        column_names = (column.name for column in parsed.find_all(exp.Column))
    elif isinstance(parsed, exp.Update):
        column_names = (
            assignment.left.name
            for assignment in parsed.args.get("expressions") or []
            if isinstance(assignment, exp.EQ) and isinstance(assignment.left, exp.Column)
        )
    elif isinstance(parsed, exp.Insert):
        schema = parsed.args.get("this")
        column_names = (
            (column.name for column in schema.expressions)
            if isinstance(schema, exp.Schema)
            else iter(())
        )
    else:
        return False
    return any(name.lower() != corrupted_column.lower() for name in column_names)


def _propagation(
    root: Mapping[str, Any] | None,
    table: str,
    column: str,
    row_filter: Mapping[str, Any],
) -> list[dict[str, Any]]:
    if root is None:
        return []

    readers = get_column_readers(
        table,
        column,
        root.get("timestamp"),
        root.get("agent_id"),
    )
    impact = [
        {
            "query_id": row.get("query_id"),
            "raw_sql": row.get("raw_sql"),
            "agent_id": row.get("agent_id"),
            "timestamp": row.get("timestamp"),
            "label": "likely",
            "hop": 2,
        }
        for row in readers
        if row.get("agent_id")
        and root.get("agent_id")
        and row.get("agent_id") != root.get("agent_id")
        and _candidate_is_later(row, root.get("timestamp"))
    ]
    if impact:
        return impact

    later_queries = get_table_history(table, limit=100)
    possible = []
    for row in later_queries:
        matches, _ = _row_filter_match(row, row_filter)
        if (
            row.get("agent_id")
            and root.get("agent_id")
            and row.get("agent_id") != root.get("agent_id")
            and _candidate_is_later(row, root.get("timestamp"))
            and matches
            and _has_other_column_access(row, column)
        ):
            possible.append(
                {
                    "query_id": row.get("query_id"),
                    "raw_sql": row.get("raw_sql"),
                    "agent_id": row.get("agent_id"),
                    "timestamp": row.get("timestamp"),
                    "label": "possible",
                    "hop": 2,
                }
            )
    return possible


def _column_literal(raw_sql: str | None, column: str) -> Any:
    if not raw_sql:
        return None
    try:
        parsed = sqlglot.parse_one(raw_sql)
    except ParseError:
        return None

    target = column.lower()
    if isinstance(parsed, exp.Update):
        for assignment in parsed.args.get("expressions") or []:
            if (
                isinstance(assignment, exp.EQ)
                and isinstance(assignment.left, exp.Column)
                and assignment.left.name.lower() == target
                and _is_literal(assignment.right)
            ):
                return _literal_value(assignment.right)
    elif isinstance(parsed, exp.Insert):
        schema = parsed.args.get("this")
        values = parsed.args.get("expression")
        if isinstance(schema, exp.Schema) and isinstance(values, exp.Values):
            columns = [item.name.lower() for item in schema.expressions]
            if target in columns and values.expressions:
                index = columns.index(target)
                row = values.expressions[0]
                if isinstance(row, exp.Tuple) and index < len(row.expressions):
                    value = row.expressions[index]
                    if _is_literal(value):
                        return _literal_value(value)
    return None


def _column_computed_value(
    raw_sql: str | None, column: str, previous_value: Any
) -> Any:
    if not raw_sql or not isinstance(previous_value, (int, float)):
        return None
    try:
        parsed = sqlglot.parse_one(raw_sql)
    except ParseError:
        return None
    if not isinstance(parsed, exp.Update):
        return None

    for assignment in parsed.args.get("expressions") or []:
        if (
            isinstance(assignment, exp.EQ)
            and isinstance(assignment.left, exp.Column)
            and assignment.left.name.lower() == column.lower()
        ):
            return _evaluate_numeric_expression(
                assignment.right, column.lower(), previous_value
            )
    return None


def _evaluate_numeric_expression(
    expression: exp.Expression, column: str, previous_value: int | float
) -> int | float | None:
    if isinstance(expression, exp.Paren):
        return _evaluate_numeric_expression(expression.this, column, previous_value)
    if isinstance(expression, exp.Column):
        if expression.name.lower() == column:
            return previous_value
        return None
    if _is_literal(expression):
        value = _literal_value(expression)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        return None
    if isinstance(expression, exp.Neg):
        value = _evaluate_numeric_expression(expression.this, column, previous_value)
        return -value if value is not None else None

    operators = {
        exp.Add: lambda left, right: left + right,
        exp.Sub: lambda left, right: left - right,
        exp.Mul: lambda left, right: left * right,
        exp.Div: lambda left, right: left / right,
        exp.Mod: lambda left, right: left % right,
    }
    operation = next(
        (function for expression_type, function in operators.items()
         if isinstance(expression, expression_type)),
        None,
    )
    if operation is None:
        return None

    left = _evaluate_numeric_expression(expression.left, column, previous_value)
    right = _evaluate_numeric_expression(expression.right, column, previous_value)
    if left is None or right is None:
        return None
    try:
        result = operation(left, right)
    except (OverflowError, TypeError, ZeroDivisionError):
        return None
    return result if isinstance(result, (int, float)) else None


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, (int, float)) and not isinstance(left, bool):
        if isinstance(right, (int, float)) and not isinstance(right, bool):
            return math.isclose(float(left), float(right), rel_tol=1e-9)
        try:
            return math.isclose(float(left), float(right), rel_tol=1e-9)
        except (TypeError, ValueError):
            return False
    return left == right


def _anomaly_score(value: Any, previous: Any) -> tuple[float, str | None]:
    if previous is None or value is None:
        return 0.0, None
    if isinstance(value, (int, float)) and isinstance(previous, (int, float)):
        if value == 0 or previous == 0:
            if value != previous:
                return 1.0, "Numeric value changed between zero and non-zero"
            return 0.0, None
        ratio = max(abs(float(value) / float(previous)), abs(float(previous) / float(value)))
        score = min(1.0, math.log10(ratio)) if ratio > 1 else 0.0
        if score:
            return score, "Magnitude changed by {:.1f}x from the previous literal".format(ratio)
        return 0.0, None
    if type(value) is not type(previous):
        return 0.75, "Value format changed from {} to {}".format(
            type(previous).__name__, type(value).__name__
        )
    return 0.0, None


def _risk_score(
    candidate: Mapping[str, Any], table: str, column: str
) -> tuple[float, str | None]:
    raw_sql = candidate.get("raw_sql")
    if not raw_sql:
        return 0.0, None
    try:
        signals = extract_signals(
            raw_sql,
            str(candidate.get("operation") or "").upper(),
            table,
            [column],
        )
    except ParseError:
        return 0.0, "Risk signal unavailable because SQL could not be parsed"
    weight = float(signals.get("operation_risk_weight", 0))
    return min(1.0, max(0.0, weight / 3.0)), None


def _candidate_is_later(candidate: Mapping[str, Any], timestamp: Any) -> bool:
    candidate_time = _timestamp_key(candidate.get("timestamp"))
    source_time = _timestamp_key(timestamp)
    return (
        candidate_time is not None
        and source_time is not None
        and candidate_time > source_time
    )


def trace_corruption(
    table: str,
    column: str,
    row_filter: str | Mapping[str, Any] | None = None,
    observed_value: Any = None,
    expected_value: Any = None,
    top_k: int = 5,
    signals: tuple[str, ...] = DEFAULT_SIGNALS,
) -> dict[str, Any]:
    """Rank column writers against an observed corruption and trace likely impact."""
    started = time.perf_counter()
    unknown_signals = set(signals).difference(WEIGHTS)
    if unknown_signals:
        raise ValueError("Unsupported score signals: {}".format(sorted(unknown_signals)))
    active_signals = tuple(dict.fromkeys(signals))
    if not active_signals:
        raise ValueError("At least one score signal must be enabled")
    if top_k < 0:
        raise ValueError("top_k must be non-negative")
    row_equalities = _parse_row_filter(row_filter)

    fetch_started = time.perf_counter()
    writers = _ordered_writers(get_column_writers(table, column))
    timings_ms: dict[str, float] = {
        "fetch_candidates": round((time.perf_counter() - fetch_started) * 1000, 3)
    }

    kept: list[dict[str, Any]] = []
    for candidate in writers:
        matches, uncertain = _row_filter_match(candidate, row_equalities)
        if matches:
            candidate["uncertain"] = uncertain
            kept.append(candidate)

    candidate_literals = [
        _column_literal(candidate.get("raw_sql"), column) for candidate in kept
    ]
    scored: list[dict[str, Any]] = []
    weight_total = sum(WEIGHTS[signal] for signal in active_signals)

    score_started = time.perf_counter()
    for index, candidate in enumerate(kept):
        literal = candidate_literals[index]
        previous = None
        candidate_time = _timestamp_key(candidate.get("timestamp"))
        for prior_index, prior in enumerate(kept):
            prior_time = _timestamp_key(prior.get("timestamp"))
            if (
                prior_index != index
                and candidate_time is not None
                and prior_time is not None
                and prior_time < candidate_time
                and candidate_literals[prior_index] is not None
            ):
                if previous is None or prior_time > previous[0]:
                    previous = (prior_time, candidate_literals[prior_index])
        previous_value = (
            expected_value
            if expected_value is not None
            else previous[1] if previous is not None else None
        )
        computed_previous = previous_value

        values: dict[str, float] = {}
        reasons: list[str] = []
        if "value" in active_signals:
            value_match = (
                observed_value is not None
                and literal is not None
                and _values_equal(literal, observed_value)
            )
            if not value_match and observed_value is not None:
                computed_value = _column_computed_value(
                    candidate.get("raw_sql"), column, computed_previous
                )
                value_match = (
                    computed_value is not None
                    and _values_equal(computed_value, observed_value)
                )
            values["value"] = float(value_match)
            if values["value"]:
                reasons.append(
                    "SET literal matches the observed value"
                    if literal is not None
                    else "SET expression evaluates to the observed value"
                )
        if "recency" in active_signals:
            values["recency"] = (
                1.0 if len(kept) <= 1 else (len(kept) - index - 1) / (len(kept) - 1)
            )
            reasons.append("Recency rank {}/{}".format(index + 1, len(kept)))
        if "anomaly" in active_signals:
            if str(candidate.get("operation") or "").upper() == "DELETE":
                anomaly, anomaly_reason = (
                    1.0,
                    "DELETE removes the target row (maximum anomaly)",
                )
            elif (
                str(candidate.get("operation") or "").upper() == "UPDATE"
                and literal is None
            ):
                computed_value = _column_computed_value(
                    candidate.get("raw_sql"), column, previous_value
                )
                if computed_value is None:
                    anomaly, anomaly_reason = (
                        0.5,
                        "Anomaly neutral because SET expression could not be evaluated",
                    )
                else:
                    anomaly, anomaly_reason = _anomaly_score(
                        computed_value, previous_value
                    )
            else:
                anomaly, anomaly_reason = _anomaly_score(literal, previous_value)
            values["anomaly"] = anomaly
            if anomaly_reason:
                reasons.append(anomaly_reason)
        if "risk" in active_signals:
            risk, risk_error = _risk_score(candidate, table, column)
            values["risk"] = risk
            if risk_error:
                reasons.append(risk_error)
            else:
                reasons.append("Rule-based operation risk {:.2f}".format(risk))
        if candidate.get("uncertain"):
            reasons.append("Row scope is uncertain")

        score = sum(WEIGHTS[name] * values[name] for name in active_signals) / weight_total
        if candidate.get("uncertain"):
            score *= 0.5
        scored.append(
            {
                "query_id": candidate.get("query_id"),
                "raw_sql": candidate.get("raw_sql"),
                "agent_id": candidate.get("agent_id"),
                "timestamp": candidate.get("timestamp"),
                "score": round(score, 6),
                "reasons": reasons,
                "uncertain": bool(candidate.get("uncertain")),
            }
        )

    scored.sort(key=lambda item: item["score"], reverse=True)
    for rank, candidate in enumerate(scored, start=1):
        candidate["rank"] = rank
    selected = scored[:top_k]
    timings_ms["scoring"] = round((time.perf_counter() - score_started) * 1000, 3)

    root = selected[0] if selected else None
    propagation_started = time.perf_counter()
    propagation = _propagation(root, table, column, row_equalities)
    timings_ms["propagation"] = round(
        (time.perf_counter() - propagation_started) * 1000, 3
    )

    audit_started = time.perf_counter()
    audit_entries: list[dict[str, Any]] = []
    for candidate in selected:
        if candidate.get("query_id") is not None:
            audit_entries.extend(get_audit_entries(candidate["query_id"]))
    timings_ms["audit"] = round((time.perf_counter() - audit_started) * 1000, 3)
    timings_ms["total"] = round((time.perf_counter() - started) * 1000, 3)

    root_cause = None
    if root is not None:
        root_cause = {
            "query_id": root["query_id"],
            "agent_id": root["agent_id"],
            "timestamp": root["timestamp"],
            "raw_sql": root["raw_sql"],
            "score": root["score"],
            "reasons": root["reasons"],
        }

    return {
        "target": {
            "table": table,
            "column": column,
            "row_filter": dict(row_equalities),
            "observed_value": observed_value,
            "expected_value": expected_value,
        },
        "candidates": selected,
        "root_cause": root_cause,
        "propagation": propagation,
        "audit_entries": audit_entries,
        "timings_ms": timings_ms,
    }
