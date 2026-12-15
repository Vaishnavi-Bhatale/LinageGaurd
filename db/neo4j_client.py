import hashlib
import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from neo4j import GraphDatabase

load_dotenv()

URI = os.getenv("NEO4J_URI")
USERNAME = os.getenv("NEO4J_USERNAME") or os.getenv("NEO4J_USER")
PASSWORD = os.getenv("NEO4J_PASSWORD")

if not all([URI, USERNAME, PASSWORD]):
    raise RuntimeError("Missing Neo4j credentials in .env")

driver = GraphDatabase.driver(URI, auth=(USERNAME, PASSWORD))


# ---------- connection / schema ----------

def verify_connection():
    driver.verify_connectivity()
    return True


def test_connection():
    with driver.session() as session:
        result = session.run("RETURN 'Connection successful!' AS message")
        for record in result:
            print(record["message"])


def setup_schema():
    """Uniqueness constraints (safe to run repeatedly)."""
    statements = [
        "CREATE CONSTRAINT agent_id IF NOT EXISTS FOR (a:Agent) REQUIRE a.id IS UNIQUE",
        "CREATE CONSTRAINT query_id IF NOT EXISTS FOR (q:Query) REQUIRE q.id IS UNIQUE",
        "CREATE CONSTRAINT table_name IF NOT EXISTS FOR (t:Table) REQUIRE t.name IS UNIQUE",
        "CREATE CONSTRAINT column_fqn IF NOT EXISTS FOR (c:Column) REQUIRE c.fqn IS UNIQUE",
    ]
    with driver.session() as session:
        for stmt in statements:
            session.run(stmt)


def reset_graph():
    """Wipe everything. Dev/demo only."""
    with driver.session() as session:
        session.run("MATCH (n) DETACH DELETE n")


# ---------- writes ----------

_ADD_QUERY = """
MERGE (a:Agent {id: $agent_id})
MERGE (q:Query {id: $qid})
  ON CREATE SET q.raw_sql = $raw_sql,
                q.operation = $operation,
                q.timestamp = $ts,
                q.agent_id = $agent_id,
                q.where_clause = $where_clause
MERGE (a)-[:EXECUTED]->(q)
MERGE (t:Table {name: $table})
MERGE (q)-[:TOUCHES]->(t)
WITH q, t
UNWIND $columns AS col
  MERGE (c:Column {fqn: $table + '.' + col})
    ON CREATE SET c.name = col, c.table_name = $table
  MERGE (t)-[:HAS_COLUMN]->(c)
  MERGE (q)-[:__EDGE__]->(c)
"""

_DELETE_ALL_COLUMNS = """
MATCH (q:Query {id: $qid}), (c:Column {table_name: $table})
MERGE (q)-[:MODIFIES]->(c)
"""


def _query_id(raw_sql, agent_id, ts):
    key = f"{raw_sql}|{agent_id}|{ts.isoformat()}"
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def add_query_to_graph(raw_sql, operation, table, columns,
                       agent_id="unknown", timestamp=None, where_clause=None):
    """Write one query into the lineage graph.

    Same (raw_sql, agent_id, timestamp) -> same Query node, so re-seeding is safe.
    """
    ts = timestamp or datetime.now(timezone.utc)
    qid = _query_id(raw_sql, agent_id, ts)

    # Fixed constants (never user input): Cypher can't parameterize relationship types
    edge = "READS" if operation == "SELECT" else "MODIFIES"
    cypher = _ADD_QUERY.replace("__EDGE__", edge)

    params = {
        "agent_id": agent_id, "qid": qid, "raw_sql": raw_sql,
        "operation": operation, "ts": ts, "table": table,
        "columns": list(columns or []), "where_clause": where_clause,
    }

    def work(tx):
        tx.run(cypher, **params).consume()
        # A DELETE removes whole rows, so it modifies every known column of the table
        if operation == "DELETE":
            tx.run(_DELETE_ALL_COLUMNS, qid=qid, table=table).consume()

    with driver.session() as session:
        session.execute_write(work)

    print(f"Added query {qid} ({agent_id}): {operation} on {table}, columns: {columns}")


def ensure_has_column_edges():
    with driver.session() as session:
        session.run(
            """
            MATCH (t:Table), (c:Column {table_name: t.name})
            MERGE (t)-[:HAS_COLUMN]->(c)
            """
        )


# ---------- reads ----------

def _iso_timestamp(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    isoformat = getattr(value, "isoformat", None)
    return isoformat() if callable(isoformat) else str(value)


def get_column_history(table, column, limit=10):
    with driver.session() as session:
        result = session.run(
            """
            MATCH (q:Query)-[:MODIFIES]->(c:Column {name: $column, table_name: $table})
            OPTIONAL MATCH (a:Agent)-[:EXECUTED]->(q)
            RETURN q.id AS query_id, q.raw_sql AS raw_sql, q.operation AS operation,
                   q.where_clause AS where_clause, q.timestamp AS timestamp, a.id AS agent_id
            ORDER BY q.timestamp DESC
            LIMIT $limit
            """,
            table=table, column=column, limit=limit
        )
        rows = []
        for record in result:
            row = dict(record)
            row["timestamp"] = _iso_timestamp(row.get("timestamp"))
            rows.append(row)
        return rows


def get_table_history(table, limit=10):
    with driver.session() as session:
        result = session.run(
            """
            MATCH (q:Query)-[:TOUCHES]->(t:Table {name: $table})
            OPTIONAL MATCH (q)-[edge:READS|MODIFIES]->(c:Column {table_name: $table})
            WITH q, collect(DISTINCT {column: c.name, access: type(edge)}) AS column_access
            OPTIONAL MATCH (a:Agent)-[:EXECUTED]->(q)
            RETURN q.id AS query_id, q.raw_sql AS raw_sql, q.operation AS operation,
                   q.where_clause AS where_clause, q.timestamp AS timestamp,
                   a.id AS agent_id, column_access
            ORDER BY q.timestamp DESC
            LIMIT $limit
            """,
            table=table, limit=limit
        )
        rows = []
        for record in result:
            row = dict(record)
            row["timestamp"] = _iso_timestamp(row.get("timestamp"))
            rows.append(row)
        return rows


def get_column_writers(table, column):
    with driver.session() as session:
        result = session.run(
            """
            MATCH (q:Query)-[:MODIFIES]->(c:Column {name: $column, table_name: $table})
            OPTIONAL MATCH (a:Agent)-[:EXECUTED]->(q)
            RETURN q.id AS query_id, q.raw_sql AS raw_sql,
                   q.where_clause AS where_clause, a.id AS agent_id,
                   q.timestamp AS timestamp, q.operation AS operation
            ORDER BY q.timestamp DESC
            """,
            table=table, column=column
        )
        rows = []
        for record in result:
            row = dict(record)
            row["timestamp"] = _iso_timestamp(row.get("timestamp"))
            rows.append(row)
        return rows


def get_column_readers(table, column, after_timestamp=None, agent_id=None):
    """Return later queries reading a column, excluding the source agent."""
    after_value = _iso_timestamp(after_timestamp)
    with driver.session() as session:
        result = session.run(
            """
            MATCH (q:Query)-[:READS]->(c:Column {name: $column, table_name: $table})
            OPTIONAL MATCH (a:Agent)-[:EXECUTED]->(q)
            WHERE ($after_timestamp IS NULL OR q.timestamp > datetime($after_timestamp))
              AND ($agent_id IS NULL OR coalesce(a.id, q.agent_id, 'unknown') <> $agent_id)
            RETURN q.id AS query_id, q.raw_sql AS raw_sql, q.operation AS operation,
                   q.timestamp AS timestamp, coalesce(a.id, q.agent_id) AS agent_id
            ORDER BY q.timestamp ASC
            LIMIT 100
            """,
            table=table,
            column=column,
            after_timestamp=after_value,
            agent_id=agent_id,
        )
        rows = []
        for record in result:
            row = dict(record)
            row["timestamp"] = _iso_timestamp(row.get("timestamp"))
            rows.append(row)
        return rows