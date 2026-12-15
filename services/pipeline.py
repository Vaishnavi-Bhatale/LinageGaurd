import hashlib
import time
from datetime import datetime, timezone

from parser import parse_query
from gatekeeper.gatekeeper import evaluate_query
from gatekeeper.rules import extract_signals
from gatekeeper.llm_risk_checker import GeminiUnavailableError
from db.neo4j_client import add_query_to_graph
from audit.audit_log import log_decision, get_entry


def _query_id(raw_sql, agent_id, timestamp):
    key = "{}|{}|{}".format(raw_sql, agent_id, timestamp.isoformat())
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def _rules_only(parsed):
    signals = extract_signals(
        parsed["raw_sql"],
        parsed["operation"],
        parsed["table"],
        parsed["columns"],
    )
    rule_block = (
        parsed["operation"] == "DELETE" and not signals["has_where_clause"]
    ) or (
        parsed["operation"] == "UPDATE" and not signals["has_where_clause"]
    ) or signals["touches_sensitive_column"]

    if rule_block:
        decision = "BLOCK"
        label = "risky"
        reason = "Gemini unavailable; rules-only fallback blocked the query."
    else:
        decision = "APPROVE"
        label = "safe"
        reason = "Gemini unavailable; rules-only fallback found no rule violation."

    return {
        "decision": decision,
        "label": label,
        "reason": reason,
        "signals": signals,
        "rule_override": rule_block,
    }


def submit_query(sql, agent_id="unknown", write=True):
    timings = {}

    parse_start = time.perf_counter()
    parsed = parse_query(sql)
    timings["parse"] = round((time.perf_counter() - parse_start) * 1000, 3)

    degraded = False
    try:
        evaluate_result = evaluate_query(parsed, timings)
    except GeminiUnavailableError:
        degraded = True
        timings["llm"] = 0.0
        evaluate_result = _rules_only(parsed)

    timestamp = datetime.now(timezone.utc)
    query_id = _query_id(parsed["raw_sql"], agent_id, timestamp)

    audit_id = log_decision(
        raw_sql=parsed["raw_sql"],
        agent_id=agent_id,
        table_name=parsed["table"],
        operation=parsed["operation"],
        decision=evaluate_result["decision"],
        label=evaluate_result["label"],
        reason=evaluate_result["reason"],
        rule_override=evaluate_result["rule_override"],
        query_id=query_id,
        created_at=timestamp.isoformat(),
    )

    graph_write_ms = 0.0
    if evaluate_result["decision"] == "APPROVE" and write:
        graph_start = time.perf_counter()
        add_query_to_graph(
            raw_sql=parsed["raw_sql"],
            operation=parsed["operation"],
            table=parsed["table"],
            columns=parsed["columns"],
            agent_id=agent_id,
            timestamp=timestamp,
            where_clause=parsed["where_clause"],
        )
        graph_write_ms = round((time.perf_counter() - graph_start) * 1000, 3)

    return {
        **evaluate_result,
        "audit_id": audit_id,
        "query_id": query_id,
        "timings_ms": {
            "parse": timings.get("parse", 0.0),
            "rules": timings.get("rules", 0.0),
            "history": timings.get("history", 0.0),
            "llm": timings.get("llm", 0.0),
            "graph_write": graph_write_ms,
        },
        "degraded": degraded,
    }


def finalize_blocked(audit_id):
    entry = get_entry(audit_id)
    if entry is None:
        raise ValueError("Audit entry not found: {}".format(audit_id))

    timestamp = datetime.fromisoformat(entry["created_at"])
    parsed = parse_query(entry["raw_sql"])
    add_query_to_graph(
        raw_sql=entry["raw_sql"],
        operation=entry["operation"],
        table=entry["table_name"],
        columns=parsed["columns"],
        agent_id=entry["agent_id"] or "unknown",
        timestamp=timestamp,
        where_clause=parsed["where_clause"],
    )
    return {
        "audit_id": audit_id,
        "query_id": entry["query_id"],
        "written": True,
    }
