# LineageGuard

LineageGuard evaluates SQL risk, records decisions, and stores lineage in Neo4j.
The dashboard is served at `/` and provides SQL evaluation, human review,
lineage tracing, and a filterable audit log. Interactive API documentation is
available at `/docs`.

## Run the API

Install dependencies and configure Neo4j (`NEO4J_URI`, `NEO4J_USERNAME`, and
`NEO4J_PASSWORD`) plus `GEMINI_API_KEY` in `.env`, then run:

```sh
pip install -r requirements.txt
uvicorn api.main:app --reload
```

## API examples

Evaluate one or multiple SQL statements:

```sh
curl -X POST http://localhost:8000/queries/evaluate \
  -H "Content-Type: application/json" \
  -d '{"sql":"UPDATE orders SET status = '\''shipped'\'' WHERE id = 1; SELECT id FROM orders","agent_id":"sales_agent"}'
```

List filtered audit events and pending reviews:

```sh
curl "http://localhost:8000/audit?decision=BLOCK&agent_id=sales_agent&table=orders&limit=25"
curl http://localhost:8000/reviews/pending
```

Approve or reject a pending review:

```sh
curl -X POST http://localhost:8000/reviews/42/approve \
  -H "Content-Type: application/json" \
  -d '{"reviewer":"reviewer@example.com","note":"Reviewed and accepted"}'
curl -X POST http://localhost:8000/reviews/43/reject \
  -H "Content-Type: application/json" \
  -d '{"reviewer":"reviewer@example.com","note":"Please correct the query"}'
```

Trace a value, view a column lineage graph, list agents, or check health:

```sh
curl "http://localhost:8000/trace?table=orders&column=total_price&row_id=1&observed=5500&expected=55000"
curl http://localhost:8000/graph/column/orders/total_price
curl http://localhost:8000/agents
curl http://localhost:8000/health
```
