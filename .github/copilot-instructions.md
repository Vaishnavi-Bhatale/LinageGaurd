PROJECT: LineageGuard. Gatekeeper blocks risky SQL; tracer finds the query/agent/time behind a corrupted value.
REPO: parser.py parse_query(sql)->{raw_sql,operation,table,columns}; gatekeeper/{gatekeeper.py evaluate_query(parsed),
rules.py extract_signals, llm_risk_checker.py check_risk}; db/neo4j_client.py (add_query_to_graph, get_column_history,
get_table_history, setup_schema, reset_graph); seed_data.py; run_eval.py; test_parser.py (terminal demo).
GRAPH: Agent-EXECUTED->Query, Query-TOUCHES->Table, Query-MODIFIES|READS->Column, Table-HAS_COLUMN->Column.
Query props: id (sha1 prefix), raw_sql, operation, timestamp (native datetime), agent_id. Planted corruption:
billing_agent "UPDATE orders SET total_price = 5500 WHERE id = 1" (should be 55000).
RULES: Python 3.11, small functions, type hints. Keep existing signatures backward compatible (new params optional).
Secrets only from .env. Add pytest tests per new module (mock Neo4j/Gemini). Never invent metrics; eval scripts compute from real runs.
Keep replies short: list files changed + commands to run. Do not paste whole files back.