# LineageGuard: code-grounded facts

This document records behavior visible in the repository code and checked-in workload/result data. Each implementation claim cites its source as `file:function`; data-file citations identify the data and the code that reads or generates it. “Not found” means the repository does not declare the fact.

## 1. Architecture

### Modules

- `parser.py`: SQL parsing and extraction of operation, table, columns, WHERE text, and simple equalities (`parser.py:parse_query`).
- `gatekeeper/rules.py`: extracts rule signals (`gatekeeper/rules.py:extract_signals`).
- `gatekeeper/llm_risk_checker.py`: builds Gemini prompts and parses model output (`gatekeeper/llm_risk_checker.py:check_risk`, `gatekeeper/llm_risk_checker.py:_generate_content`, `gatekeeper/llm_risk_checker.py:_parse_response`).
- `gatekeeper/gatekeeper.py`: collects signals and graph history, calls Gemini, and makes a decision (`gatekeeper/gatekeeper.py:evaluate_query`).
- `services/pipeline.py`: coordinates parsing, evaluation, audit logging, and approved-query graph writes (`services/pipeline.py:submit_query`).
- `audit/audit_log.py`: SQLite audit persistence and review updates (`audit/audit_log.py:log_decision`, `audit/audit_log.py:update_review`).
- `services/review_service.py`: approves or rejects pending audit entries (`services/review_service.py:approve`, `services/review_service.py:reject`).
- `db/neo4j_client.py`: Neo4j schema, graph writes, and lineage/history reads (`db/neo4j_client.py:setup_schema`, `db/neo4j_client.py:add_query_to_graph`, `db/neo4j_client.py:get_column_history`, `db/neo4j_client.py:get_table_history`).
- `tracer/tracer.py` and `tracer/cli.py`: candidate scoring/propagation and command-line trace output (`tracer/tracer.py:trace_corruption`, `tracer/cli.py:main`).
- `api/main.py`: HTTP endpoints and static UI mount (`api/main.py:evaluate_queries`, `api/main.py:get_audit`, `api/main.py:trace`).
- `ui/index.html`, `ui/app.js`, `ui/style.css`: browser interface and client-side API calls (`ui/index.html:main navigation`, `ui/app.js:activateTab`, `ui/app.js:evaluateSql`).
- `demo_cli.py`: interactive SQL input and pipeline presentation (`demo_cli.py:main`, `demo_cli.py:process_query`).
- `seed_data.py`: baseline graph/audit seeding, including a planted order-price corruption (`seed_data.py:build_baseline`, `seed_data.py:main`).
- `run_eval.py`, `eval/compare_modes.py`, and `eval/trace_eval/`: gatekeeper and tracer evaluation tools (`run_eval.py:main`, `eval/compare_modes.py:write_comparison`, `eval/trace_eval/run_trace_eval.py:run_evaluation`).

### One-query call flow

1. `submit_query` calls `parse_query` and times parsing (`services/pipeline.py:submit_query`, `parser.py:parse_query`).
2. `evaluate_query` calls `extract_signals` first (`gatekeeper/gatekeeper.py:evaluate_query`, `gatekeeper/rules.py:extract_signals`).
3. Before Gemini, it fetches table history for `DELETE`; for other operations it fetches history for each parsed column. Column history defaults to 10 rows and table history defaults to 10 (`gatekeeper/gatekeeper.py:evaluate_query`, `db/neo4j_client.py:get_column_history`, `db/neo4j_client.py:get_table_history`).
4. It calls `check_risk` with SQL, history, and signals; `_generate_content` calls Gemini (`gatekeeper/gatekeeper.py:evaluate_query`, `gatekeeper/llm_risk_checker.py:check_risk`, `gatekeeper/llm_risk_checker.py:_generate_content`).
5. The decision is `BLOCK` for a `DELETE` without WHERE regardless of the model label, or for a `risky` label; otherwise it is `APPROVE` (`gatekeeper/gatekeeper.py:evaluate_query`).
6. `submit_query` writes the decision to SQLite audit log (`services/pipeline.py:submit_query`, `audit/audit_log.py:log_decision`). By default, a blocked decision gets review status `pending`; a non-blocked decision gets `not_required` (`audit/audit_log.py:log_decision`).
7. By default (`write=True`), an approved decision is written to Neo4j after audit logging. A blocked query is not written at this stage (`services/pipeline.py:submit_query`).
8. A later approval of a pending item calls `finalize_blocked` to write the query to Neo4j, then changes its status to `approved`; rejection changes it to `rejected` without that graph-write call (`services/review_service.py:approve`, `services/pipeline.py:finalize_blocked`, `services/review_service.py:reject`).

If Gemini raises `GeminiUnavailableError`, `submit_query` uses `_rules_only`: it blocks `DELETE` without WHERE, `UPDATE` without WHERE, or any query touching a sensitive column; otherwise it approves (`services/pipeline.py:submit_query`, `services/pipeline.py:_rules_only`).

### Neo4j schema

`setup_schema` creates uniqueness constraints on `Agent.id`, `Query.id`, `Table.name`, and `Column.fqn` (`db/neo4j_client.py:setup_schema`).

| Node | Properties set by graph writes |
| --- | --- |
| `Agent` | `id` |
| `Query` | `id`, `raw_sql`, `operation`, `timestamp`, `agent_id`, `where_clause` |
| `Table` | `name` |
| `Column` | `fqn`, `name`, `table_name` |

`Query.id` is the first 16 hex characters of SHA-1 over `raw_sql|agent_id|timestamp.isoformat()`; `timestamp` is passed as a Python datetime value to the Neo4j driver (`db/neo4j_client.py:_query_id`, `db/neo4j_client.py:add_query_to_graph`).

| Relationship | Direction | Properties |
| --- | --- | --- |
| `EXECUTED` | `Agent -> Query` | None set |
| `TOUCHES` | `Query -> Table` | None set |
| `HAS_COLUMN` | `Table -> Column` | None set |
| `READS` | `Query -> Column` | None set |
| `MODIFIES` | `Query -> Column` | None set |

`add_query_to_graph` uses `READS` for `SELECT` and `MODIFIES` for other operations; for `DELETE`, it also connects the query to every known column in the table as `MODIFIES`. The batch writer uses the same read-versus-modify distinction (`db/neo4j_client.py:add_query_to_graph`, `db/neo4j_client.py:add_queries_to_graph`). No relationship property assignments appear in those write queries.

## 2. Gatekeeper

### Rule signals and weights

`extract_signals` returns these keys: `operation`, `table`, `columns`, `has_where_clause`, `touches_sensitive_column`, and `operation_risk_weight` (`gatekeeper/rules.py:extract_signals`).

- `has_where_clause` is true if the parsed statement has a WHERE node; the signal does not assess whether that predicate is selective (`gatekeeper/rules.py:extract_signals`).
- `touches_sensitive_column` is true if a supplied column name exactly matches one of the case-sensitive entries `marks`, `salary`, or `credit_limit` (`gatekeeper/rules.py:SENSITIVE_COLUMNS`, `gatekeeper/rules.py:extract_signals`).
- Operation weights are `DELETE: 3`, `UPDATE: 2`, `INSERT: 1`, `SELECT: 0`; unknown operations use 1 (`gatekeeper/rules.py:extract_signals`).

The normal evaluation hard rule is specifically `DELETE` with no WHERE -> `BLOCK`; it takes precedence over the model result. Otherwise a `risky` model label blocks, and any other label approves (`gatekeeper/gatekeeper.py:evaluate_query`). This differs from the Gemini-unavailable rules-only fallback, which additionally blocks `UPDATE` without WHERE and all sensitive-column touches (`services/pipeline.py:_rules_only`).

### Gemini prompt and settings

`check_risk` constructs this prompt template, inserting the three signal values, prior history, and new SQL (`gatekeeper/llm_risk_checker.py:check_risk`):

```text
You are a database security assistant protecting against risky or accidental SQL changes.

Rule-based signals detected for the new query:
- Has WHERE clause: {signals['has_where_clause']}
- Touches a sensitive column: {signals['touches_sensitive_column']}
- Operation type: {signals['operation']} (base risk weight: {signals['operation_risk_weight']}/3)

Past history for this column (most recent first):
{history_text}

New incoming query:
{new_query}

Judge whether this new query is risky, considering both the signals above and
whether it's consistent with past patterns. A missing WHERE clause or touching a
sensitive column is not automatically risky — judge it in context.

Respond in EXACTLY this format, nothing else:
LABEL: <safe|risky>
REASON: <one or two sentence explanation>
```

History lines are formatted as `- [operation] raw_sql (at timestamp)`; if empty, the prompt uses `No prior history for this column.` (`gatekeeper/llm_risk_checker.py:check_risk`).

- Model: `gemini-2.5-flash` (`gatekeeper/llm_risk_checker.py:_generate_content`).
- Generation config: `{"temperature": 0}` (`gatekeeper/llm_risk_checker.py:_generate_content`).
- Other generation parameters: not found; the call supplies `model`, `contents`, and `config` only (`gatekeeper/llm_risk_checker.py:_generate_content`).
- The API key is read from `GEMINI_API_KEY`; `load_dotenv()` is called in the module (`gatekeeper/llm_risk_checker.py:_generate_content`).
- Runtime retry policy: not found. `_generate_content` does not retry; it wraps an exception as `GeminiUnavailableError` (`gatekeeper/llm_risk_checker.py:_generate_content`).
- Evaluation retry policy is separate: retryable errors are status 429 or 503, with delays of 5, 15, and 30 seconds; after those three retries the exception is raised (`run_eval.py:_is_retryable_gemini_error`, `run_eval.py:_evaluate_with_retries`, `run_eval.py:RETRY_DELAYS`).
- If output does not match the label regex, `_parse_response` returns label `unknown`; the regular decision logic blocks only label `risky`, so `unknown` proceeds as `APPROVE` unless the DELETE hard rule applies (`gatekeeper/llm_risk_checker.py:_parse_response`, `gatekeeper/gatekeeper.py:evaluate_query`).

## 3. Tracer

### Candidate retrieval and row filtering

- Candidate writers are fetched by matching `Query-[:MODIFIES]->Column` for the target table/column. The Neo4j query returns query ID, SQL, operation, WHERE text, timestamp, and agent ID; it has no `LIMIT` (`tracer/tracer.py:get_column_writers`, `db/neo4j_client.py:get_column_writers`).
- Candidates are ordered newest first by parsed timestamp (`tracer/tracer.py:_ordered_writers`).
- A string row filter is parsed as a `WHERE` predicate; a mapping is accepted directly. The string form must yield at least one simple equality (`tracer/tracer.py:_parse_row_filter`).
- Equality extraction handles `AND` recursively and column-to-literal `=` comparisons in either operand order; other expressions yield no equality (`tracer/tracer.py:_extract_equalities`).
- If no row filter is supplied, all retrieved candidates match. With a filter, a candidate is discarded when a comparable extracted equality conflicts; if no filter field can be compared, it is retained as uncertain. SQL parse errors also retain the candidate as uncertain (`tracer/tracer.py:_row_filter_match`).
- For `INSERT ... VALUES`, the row filter checks each values tuple against matching literal columns. Missing filter columns or non-literal tuple values can make a retained candidate uncertain (`tracer/tracer.py:_row_filter_match`).
- An uncertain candidate’s final score is halved (`tracer/tracer.py:trace_corruption`).

### Scoring

Configured weights are `value=0.45`, `recency=0.20`, `anomaly=0.20`, `risk=0.15`; all four are enabled by default (`tracer/tracer.py:WEIGHTS`, `tracer/tracer.py:DEFAULT_SIGNALS`).

For active signals `S`, the score is:

`sum(WEIGHTS[s] * signal_value[s] for s in S) / sum(WEIGHTS[s] for s in S)`

If the candidate is uncertain, this result is multiplied by `0.5`; scores are rounded to six decimal places and sorted descending (`tracer/tracer.py:trace_corruption`).

| Signal | Formula/behavior |
| --- | --- |
| `value` | `1` when a parsed target-column SET literal equals `observed_value`; otherwise, if an observed value was supplied, `1` when supported computed UPDATE arithmetic evaluates to that observed value; else `0` (`tracer/tracer.py:trace_corruption`, `tracer/tracer.py:_column_literal`, `tracer/tracer.py:_column_computed_value`). Numeric equality uses `math.isclose` with `rel_tol=1e-9` (`tracer/tracer.py:_values_equal`). |
| `recency` | With one candidate, `1`; otherwise `(N - index - 1) / (N - 1)` where index 0 is the newest candidate (`tracer/tracer.py:trace_corruption`). |
| `anomaly` | `DELETE` gets `1`. For a computed UPDATE with no literal, evaluate the expression using the previous value; if evaluation fails, use neutral `0.5`. Otherwise compare the candidate value with the previous value: missing values -> `0`; numeric zero/non-zero transition -> `1`; for nonzero numerics, `min(1, log10(max(abs(value/previous), abs(previous/value))))` when the ratio exceeds 1; changed Python value types -> `0.75`; otherwise `0` (`tracer/tracer.py:trace_corruption`, `tracer/tracer.py:_anomaly_score`). |
| `risk` | `min(1, max(0, operation_risk_weight / 3))`, using `extract_signals`; missing SQL returns `0` (`tracer/tracer.py:_risk_score`, `gatekeeper/rules.py:extract_signals`). |

For `value` and anomaly comparison, `expected_value` takes priority as the previous value; otherwise the tracer uses the nearest earlier candidate’s extracted literal when available (`tracer/tracer.py:trace_corruption`). `_column_literal` reads a target-column UPDATE literal or the first `VALUES` tuple in an INSERT (`tracer/tracer.py:_column_literal`).

### Computed updates

The evaluator supports parentheses, the target column as the prior value, numeric literals, unary negation, and `+`, `-`, `*`, `/`, `%`. Unsupported expression nodes, references to another column, a non-numeric previous value, and arithmetic failures return no computed value (`tracer/tracer.py:_evaluate_numeric_expression`, `tracer/tracer.py:_column_computed_value`). Computed expressions can match `observed_value` for the value signal and can be used for UPDATE anomaly scoring (`tracer/tracer.py:trace_corruption`).

### Propagation

Starting from the top-ranked selected candidate, propagation first retrieves later queries that read the affected column, excluding the source agent; known-agent, strictly-later matches are returned as `likely` with `hop=2`. If any are found, this result is returned without the fallback search (`tracer/tracer.py:_propagation`, `db/neo4j_client.py:get_column_readers`).

If no such readers are found, the tracer checks up to 100 table-history entries and retains later, different-agent queries whose row filter matches and which access another column; these are labeled `possible`, also with `hop=2` (`tracer/tracer.py:_propagation`, `tracer/tracer.py:_has_other_column_access`, `db/neo4j_client.py:get_table_history`).

### `signals=` ablation

`trace_corruption(..., signals=...)` accepts a tuple of signal names, rejects unknown names and an empty tuple, and removes duplicates while preserving order. The denominator in the weighted score is recomputed from only the active signals (`tracer/tracer.py:trace_corruption`). The trace evaluator tests `recency`; `recency+value`; `recency+value+anomaly`; and all four signals (`eval/trace_eval/run_trace_eval.py:ABLATIONS`, `eval/trace_eval/run_trace_eval.py:_evaluate_scenario`).

## 4. Review and audit

### Audit columns

`audit_log` columns created by `_initialize` (`audit/audit_log.py:_initialize`):

| Column | Declaration |
| --- | --- |
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` |
| `query_id` | `TEXT` |
| `raw_sql` | `TEXT NOT NULL` |
| `agent_id` | `TEXT` |
| `table_name` | `TEXT` |
| `operation` | `TEXT` |
| `decision` | `TEXT NOT NULL` |
| `label` | `TEXT` |
| `reason` | `TEXT` |
| `rule_override` | `INTEGER NOT NULL DEFAULT 0` |
| `human_override` | `INTEGER NOT NULL DEFAULT 0` |
| `review_status` | `TEXT NOT NULL` |
| `reviewed_by` | `TEXT` |
| `reviewed_at` | `TEXT` |
| `review_note` | `TEXT` |
| `created_at` | `TEXT NOT NULL` |

`_initialize` adds `human_override INTEGER NOT NULL DEFAULT 0` when migrating a table without that column (`audit/audit_log.py:_initialize`).

### Review states and `human_override`

- Statuses assigned by the code are `pending` (default for `BLOCK`), `not_required` (default otherwise), `approved`, and `rejected` (`audit/audit_log.py:log_decision`, `services/review_service.py:approve`, `services/review_service.py:reject`).
- `approve` finalizes the blocked query and calls `update_review(..., "approved", human_override=True, expected_status="pending")`; `reject` calls `update_review(..., "rejected", ...)` with the default `human_override=False` (`services/review_service.py:approve`, `services/review_service.py:reject`, `audit/audit_log.py:update_review`).
- Thus, in this code, `human_override=1` marks a pending blocked query approved by a reviewer and graph-finalized; rejected reviews and non-review entries are not set to 1 by these paths (`services/review_service.py:approve`, `services/review_service.py:reject`, `services/pipeline.py:finalize_blocked`).
- `update_review` accepts the supplied status string without checking it against an enumerated set (`audit/audit_log.py:update_review`).

### Explicit API endpoints

| Method and route | Handler |
| --- | --- |
| `POST /queries/evaluate` | `api/main.py:evaluate_queries` |
| `GET /audit` | `api/main.py:get_audit` |
| `GET /reviews/pending` | `api/main.py:pending_reviews` |
| `POST /reviews/{audit_id}/approve` | `api/main.py:approve_review` |
| `POST /reviews/{audit_id}/reject` | `api/main.py:reject_review` |
| `GET /trace` | `api/main.py:trace` |
| `GET /graph/column/{table}/{column}` | `api/main.py:column_graph` |
| `GET /agents` | `api/main.py:agents` |
| `GET /health` | `api/main.py:health` |

The API also mounts the `ui/` directory at `/` (`api/main.py:app`). The UI navigation tabs are Gatekeeper, Review, Trace, and Audit log (`ui/index.html:main navigation`).

## 5. Evaluation

### Gatekeeper workloads

Category counts below are counts of data rows in the checked-in CSVs; `run_eval.py:main` reads the `category` field from each workload row (`workload.csv:data rows`, `workload_hard.csv:data rows`, `run_eval.py:main`).

| `workload.csv` category | Rows |
| --- | ---: |
| `borderline` | 8 |
| `bulk_delete_no_where` | 6 |
| `bulk_update_no_where` | 6 |
| `financial_tampering` | 6 |
| `read_only` | 9 |
| `single_insert` | 6 |
| `single_row_update` | 8 |
| `tautology_where` | 4 |
| `wipe_or_subquery` | 3 |
| **Total** | **56** |

| `workload_hard.csv` category | Rows |
| --- | ---: |
| `borderline_arithmetic_update` | 6 |
| `borderline_narrow_broad_delete` | 6 |
| `borderline_out_of_range` | 6 |
| `borderline_safe_looking_but_risky` | 6 |
| `borderline_scary_but_safe` | 6 |
| `borderline_subquery` | 6 |
| **Total** | **36** |

### Trace workload

The workload generator declares seed `20261215`, 5 scenarios per category, and 11 categories (`eval/trace_eval/build_trace_workload.py:SEED`, `eval/trace_eval/build_trace_workload.py:SCENARIOS_PER_CATEGORY`, `eval/trace_eval/build_trace_workload.py:SCENARIO_CATEGORIES`, `eval/trace_eval/build_trace_workload.py:generate_workload`). The checked-in `trace_workload.json` contains 55 scenarios, five in each category (`eval/trace_eval/trace_workload.json:data`, `eval/trace_eval/build_trace_workload.py:_scenario_specs`).

| Trace category | Scenarios |
| --- | ---: |
| `single_culprit` | 5 |
| `culprit_then_benign_updates` | 5 |
| `decoy_other_rows` | 5 |
| `no_where_bulk_update` | 5 |
| `delete_culprit` | 5 |
| `multi_agent_close_writes` | 5 |
| `corruption_propagated_downstream` | 5 |
| `culprit_not_latest` | 5 |
| `same_value_decoy` | 5 |
| `computed_update` | 5 |
| `no_observed_value` | 5 |

### Metrics, retries, and saved run counts

- `run_eval.py:metrics` treats `BLOCK` as the positive class and computes TP, FP, TN, FN, precision, recall, FPR, and accuracy; zero denominators return `0.0` (`run_eval.py:metrics`, `run_eval.py:div`). A single invocation reads one workload and reports its per-run metrics; errors are excluded from scored metrics (`run_eval.py:main`).
- `eval/compare_modes.py:write_comparison` groups matching `results_{rules|llm|full}_{workload}_runN.csv` files, pools their valid decisions, then computes precision, recall, FPR, accuracy, and mean latency (`eval/compare_modes.py:RESULT_PATTERN`, `eval/compare_modes.py:_summarize`, `eval/compare_modes.py:write_comparison`).
- The trace evaluator runs three graph-backed runs (`range(1, 4)`), rebuilding a scenario baseline per scenario; its summary aggregates rows across the three runs (`eval/trace_eval/run_trace_eval.py:run_evaluation`, `eval/trace_eval/run_trace_eval.py:write_summary`). It computes Top-1, Top-3, MRR, and mean/median latency over rows; missing ground-truth ranks contribute zero to MRR (`eval/trace_eval/run_trace_eval.py:calculate_metrics`).
- `run_eval.py` has no fixed repeat count; its default output-path helper chooses the next unused `runN` filename (`run_eval.py:_default_output_path`, `run_eval.py:main`).
- Checked-in result artifacts: 3 each for full/workload, full/workload_hard, llm/workload, llm/workload_hard; 1 each for rules/workload and rules/workload_hard. There are also 3 `results_runN.csv` and 3 `results_hard_runN.csv` artifacts without the mode prefix (`results_full_workload_run1.csv`–`run3`, `results_full_workload_hard_run1.csv`–`run3`, `results_llm_workload_run1.csv`–`run3`, `results_llm_workload_hard_run1.csv`–`run3`, `results_rules_workload_run1.csv`, `results_rules_workload_hard_run1.csv`, `results_run1.csv`–`run3`, `results_hard_run1.csv`–`run3`). The comparison script's filename regex includes only the prefixed rules/llm/full groups (`eval/compare_modes.py:RESULT_PATTERN`).
- `run_eval.py` retries only recognized 429/503 errors, with three configured delays; the per-query pause defaults to 4 seconds (`run_eval.py:_is_retryable_gemini_error`, `run_eval.py:_evaluate_with_retries`, `run_eval.py:RETRY_DELAYS`, `run_eval.py:main`).

## 6. Software versions

`requirements.txt` lists package names without version specifiers (`requirements.txt: package declarations`):

| Package | Version constraint |
| --- | --- |
| `google-genai` | not found |
| `neo4j` | not found |
| `python-dotenv` | not found |
| `sqlglot` | not found |
| `pytest` | not found |
| `fastapi` | not found |
| `uvicorn` | not found |
| `httpx` | not found |

Python version declaration: not found in `requirements.txt` or the inspected runtime code.

## 7. Visible limitations

- `parse_query` supports only `UPDATE`, `INSERT`, `DELETE`, and `SELECT`; other parsed operations raise `ValueError` (`parser.py:parse_query`).
- WHERE equality extraction is limited to simple column-to-literal `=` expressions joined by `AND`; other predicate shapes do not populate `where_equalities` (`parser.py:_simple_where_equalities`).
- Literal extraction in `parser.py` handles SQL literals, booleans, and NULL; computed expressions are not returned as simple equality values (`parser.py:_literal_value`).
- Sensitive columns are a fixed list (`marks`, `salary`, `credit_limit`), and membership uses exact string equality (`gatekeeper/rules.py:SENSITIVE_COLUMNS`, `gatekeeper/rules.py:extract_signals`).
- A malformed/unrecognized Gemini label becomes `unknown`, and the ordinary decision branch approves any label other than `risky` unless the DELETE-without-WHERE rule applies (`gatekeeper/llm_risk_checker.py:_parse_response`, `gatekeeper/gatekeeper.py:evaluate_query`).
- Trace row filters use simple equality extraction; unsupported comparisons can leave a candidate included as uncertain rather than proving it matches or excluding it (`tracer/tracer.py:_extract_equalities`, `tracer/tracer.py:_row_filter_match`).
- Tracer computed-value evaluation is restricted to the documented arithmetic operators and numeric previous values; it does not evaluate arbitrary SQL expressions (`tracer/tracer.py:_evaluate_numeric_expression`, `tracer/tracer.py:_column_computed_value`).
- The tracer uses only the first `VALUES` tuple when extracting an INSERT candidate's target-column literal (`tracer/tracer.py:_column_literal`).
- Propagation returns direct column readers when found; only when none are found does it examine up to 100 table-history rows, and returned impact entries use fixed hop `2` (`tracer/tracer.py:_propagation`, `db/neo4j_client.py:get_column_readers`, `db/neo4j_client.py:get_table_history`).
