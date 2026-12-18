import json
import os
from pathlib import Path
from json import JSONDecodeError

import sqlglot
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, Field
from sqlglot.errors import ParseError

from audit import audit_log
from db import neo4j_client
from services import pipeline, review_service
from tracer.tracer import trace_corruption


NEO4J_EXCEPTIONS = (DriverError, Neo4jError)


class EvaluateRequest(BaseModel):
    sql: str = Field(min_length=1)
    agent_id: str | None = None


class ReviewRequest(BaseModel):
    reviewer: str = Field(min_length=1)
    note: str | None = None


app = FastAPI(title="LineageGuard API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS", "http://localhost:3000,http://localhost:5173"
        ).split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _raise_database_unavailable(error):
    raise HTTPException(
        status_code=503, detail="Neo4j is unavailable: {}".format(error)
    ) from error


def _parse_value(value):
    if value is None:
        return None
    try:
        return json.loads(value)
    except JSONDecodeError:
        return value


@app.post("/queries/evaluate")
def evaluate_queries(request: EvaluateRequest):
    try:
        statements = [
            expression.sql()
            for expression in sqlglot.parse(request.sql)
            if expression is not None
        ]
    except ParseError as error:
        raise HTTPException(status_code=400, detail="Invalid SQL: {}".format(error))
    if not statements:
        raise HTTPException(status_code=400, detail="SQL must contain a statement")

    results = []
    try:
        for statement in statements:
            result = pipeline.submit_query(
                statement, agent_id=request.agent_id or "unknown"
            )
            results.append({**result, "raw_sql": statement})
    except NEO4J_EXCEPTIONS as error:
        _raise_database_unavailable(error)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    return results if len(results) > 1 else results[0]


@app.get("/audit")
def get_audit(
    decision: str | None = None,
    agent_id: str | None = None,
    table: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
):
    filters = {
        key: value
        for key, value in {
            "decision": decision,
            "agent_id": agent_id,
            "table_name": table,
        }.items()
        if value is not None
    }
    return audit_log.get_entries(filters, limit=limit)


@app.get("/reviews/pending")
def pending_reviews():
    return review_service.list_pending()


def _review(audit_id, request, action):
    try:
        return action(audit_id, request.reviewer, request.note)
    except review_service.ReviewNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error))
    except review_service.ReviewAlreadyHandledError as error:
        raise HTTPException(status_code=409, detail=str(error))
    except NEO4J_EXCEPTIONS as error:
        _raise_database_unavailable(error)


@app.post("/reviews/{audit_id}/approve")
def approve_review(audit_id: int, request: ReviewRequest):
    return _review(audit_id, request, review_service.approve)


@app.post("/reviews/{audit_id}/reject")
def reject_review(audit_id: int, request: ReviewRequest):
    return _review(audit_id, request, review_service.reject)


@app.get("/trace")
def trace(
    table: str,
    column: str,
    row_id: str | None = None,
    observed: str | None = None,
    expected: str | None = None,
):
    row_filter = {"id": _parse_value(row_id)} if row_id is not None else None
    try:
        return trace_corruption(
            table,
            column,
            row_filter=row_filter,
            observed_value=_parse_value(observed),
            expected_value=_parse_value(expected),
        )
    except NEO4J_EXCEPTIONS as error:
        _raise_database_unavailable(error)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.get("/graph/column/{table}/{column}")
def column_graph(table: str, column: str):
    try:
        return neo4j_client.get_column_graph(table, column)
    except NEO4J_EXCEPTIONS as error:
        _raise_database_unavailable(error)


@app.get("/agents")
def agents():
    try:
        return neo4j_client.get_agents()
    except NEO4J_EXCEPTIONS as error:
        _raise_database_unavailable(error)


@app.get("/health")
def health():
    try:
        neo4j_client.verify_connection()
        return {"status": "ok"}
    except NEO4J_EXCEPTIONS as error:
        _raise_database_unavailable(error)


app.mount(
    "/",
    StaticFiles(directory=Path(__file__).resolve().parent.parent / "ui", html=True),
    name="ui",
)
