import re

from parser import parse_query
from db.neo4j_client import add_query_to_graph
from gatekeeper.gatekeeper import evaluate_query


def process_query(sql):
    try:
        parsed = parse_query(sql)
    except Exception as e:
        print(f"Could not parse this SQL. Error: {e}\n")
        return

    try:
        result = evaluate_query(parsed)
    except Exception as e:
        print(f"Gatekeeper error: {e}\n")
        return

    print("\n" + "=" * 60)
    print("RULE-BASED SIGNALS (Layer 1)")
    print("=" * 60)
    for key, value in result["signals"].items():
        print(f"  {key}: {value}")

    print("\n" + "=" * 60)
    print("LLM-BASED RISK ANALYSIS (Layer 2)")
    print("=" * 60)
    print(f"  Risk Label : {result['label'].upper()}")
    print(f"  Reasoning  : {result['reason']}")

    print("\n" + "=" * 60)
    print("FINAL DECISION")
    print("=" * 60)
    print(f"  >> {result['decision']}")
    print(f"  Rule override: {result['rule_override']}")
    print("=" * 60 + "\n")

    if result["decision"] == "APPROVE":
        add_query_to_graph(
            raw_sql=parsed["raw_sql"],
            operation=parsed["operation"],
            table=parsed["table"],
            columns=parsed["columns"],
        )
        print("Written to lineage graph.\n")
    else:
        print("BLOCKED - not written to the graph.\n")


# ---------- multi-line input ----------

STATEMENT_START = re.compile(r"^\s*(select|insert|update|delete|with)\b", re.IGNORECASE)


def read_block():
    """Read lines until an empty line. Returns None on end of input."""
    lines = []
    while True:
        try:
            line = input("Enter SQL (empty line to run): " if not lines else "... ")
        except EOFError:
            return "\n".join(lines) if lines else None
        if not line.strip():
            if lines:
                return "\n".join(lines)
            continue  # ignore empty Enter presses before any text
        lines.append(line)


def _split_on_semicolons(text):
    """Split on ';' but not inside single-quoted strings."""
    parts, buf, in_quote = [], [], False
    for ch in text:
        if ch == "'":
            in_quote = not in_quote
        if ch == ";" and not in_quote:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [" ".join(p.split()) for p in parts if p.strip()]


def split_statements(text):
    """One block of text -> list of single-line SQL statements.

    - If the text uses semicolons, split on them (a statement may span lines).
    - Otherwise a new statement starts at each line that begins with
      SELECT / INSERT / UPDATE / DELETE / WITH; other lines continue the
      previous statement.
    """
    if ";" in text:
        return _split_on_semicolons(text)

    statements, current = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        if STATEMENT_START.match(line) and current:
            statements.append(" ".join(current))
            current = []
        current.append(" ".join(line.split()))
    if current:
        statements.append(" ".join(current))
    return statements


def main():
    print("LineageGuard Gatekeeper")
    print("Type or paste one or more SQL queries (multi-line is fine).")
    print("Press Enter on an empty line to run them, or type 'exit' to quit.\n")

    while True:
        block = read_block()
        if block is None or block.strip().lower() in ("exit", "quit", "q"):
            print("Goodbye.")
            break

        statements = split_statements(block)
        for i, sql in enumerate(statements, start=1):
            if len(statements) > 1:
                print(f"\n########## Query {i} of {len(statements)} ##########")
            print(f"SQL: {sql}")
            process_query(sql)


if __name__ == "__main__":
    main()