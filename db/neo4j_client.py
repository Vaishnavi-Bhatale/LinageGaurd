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

_ADD_QUERIES = """
UNWIND $queries AS item
MERGE (a:Agent {id: item.agent_id})
MERGE (q:Query {id: item.qid})
  ON CREATE SET q.raw_sql = item.raw_sql,
                q.operation = item.operation,
                q.timestamp = item.ts,
                q.agent_id = item.agent_id,
                q.where_clause = item.where_clause
MERGE (a)-[:EXECUTED]->(q)
MERGE (t:Table {name: item.table})
MERGE (q)-[:TOUCHES]->(t)
WITH q, t, item
FOREACH (col IN item.columns |
  MERGE (c:Column {fqn: item.table + '.' + col})
    ON CREATE SET c.name = col, c.table_name = item.table
  MERGE (t)-[:HAS_COLUMN]->(c)
  FOREACH (_ IN CASE WHEN item.operation = 'SELECT' THEN [1] ELSE [] END |
    MERGE (q)-[:READS]->(c)
  )
  FOREACH (_ IN CASE WHEN item.operation = 'SELECT' THEN [] ELSE [1] END |
    MERGE (q)-[:MODIFIES]->(c)
  )
)
WITH q, item
OPTIONAL MATCH (c:Column {table_name: item.table})
WITH q, item, collect(c) AS table_columns
FOREACH (column IN CASE WHEN item.operation = 'DELETE' THEN table_columns ELSE [] END |
  MERGE (q)-[:MODIFIES]->(column)
)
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
    return qid


def add_queries_to_graph(queries):
    """Write multiple queries in one transaction and return their Query ids."""
    records = []
    for query in queries:
        timestamp = query.get("timestamp") or datetime.now(timezone.utc)
        record = {
            "agent_id": query.get("agent_id", "unknown"),
            "raw_sql": query["raw_sql"],
            "operation": query["operation"],
            "table": query["table"],
            "columns": list(query.get("columns") or []),
            "where_clause": query.get("where_clause"),
            "ts": timestamp,
        }
        record["qid"] = _query_id(
            record["raw_sql"], record["agent_id"], timestamp
        )
        records.append(record)

    if not records:
        return []

    with driver.session() as session:
        session.execute_write(
            lambda tx: tx.run(_ADD_QUERIES, queries=records).consume()
        )
    return [record["qid"] for record in records]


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


def _graph_node(node):
    if node is None:
        return None
    props = dict(node)
    labels = set(node.labels)
    if "Query" in labels:
        node_id = str(props["id"])
        node_type = "Query"
        label = props.get("operation") or node_type
    elif "Agent" in labels:
        node_id = str(props["id"])
        node_type = "Agent"
        label = node_id
    elif "Table" in labels:
        node_id = str(props["name"])
        node_type = "Table"
        label = node_id
    elif "Column" in labels:
        node_id = str(
            props.get("fqn")
            or "{}.{}".format(props.get("table_name"), props.get("name"))
        )
        node_type = "Column"
        label = node_id
    else:
        return None

    def json_value(value):
        if isinstance(value, dict):
            return {key: json_value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [json_value(item) for item in value]
        isoformat = getattr(value, "isoformat", None)
        if callable(isoformat):
            return isoformat()
        return value if value is None or isinstance(value, (str, int, float, bool)) else str(value)

    return {
        "id": node_id,
        "label": label,
        "type": node_type,
        "props": {key: json_value(value) for key, value in props.items()},
    }


def get_column_graph(table, column):
    with driver.session() as session:
        result = session.run(
            """
            MATCH (c:Column {table_name: $table, name: $column})
            OPTIONAL MATCH (q:Query)-[r:READS|MODIFIES]->(c)
            OPTIONAL MATCH (a:Agent)-[ar:EXECUTED]->(q)
            OPTIONAL MATCH (t:Table {name: $table})-[tr:HAS_COLUMN]->(c)
            RETURN c, q, r, a, ar, t, tr
            """,
            table=table,
            column=column,
        )
        nodes = {}
        edges = {}
        for record in result:
            for key in ("c", "q", "a", "t"):
                node = _graph_node(record[key])
                if node is not None:
                    nodes[node["id"]] = node
            for key in ("r", "ar", "tr"):
                relationship = record[key]
                if relationship is None:
                    continue
                source = _graph_node(relationship.start_node)
                target = _graph_node(relationship.end_node)
                if source is None or target is None:
                    continue
                edge = {
                    "source": source["id"],
                    "target": target["id"],
                    "type": relationship.type,
                }
                edges[(edge["source"], edge["target"], edge["type"])] = edge
        return {"nodes": list(nodes.values()), "edges": list(edges.values())}


def get_agents():
    with driver.session() as session:
        result = session.run("MATCH (a:Agent) RETURN a.id AS id ORDER BY id")
        return [record["id"] for record in result]