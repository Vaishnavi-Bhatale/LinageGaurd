import sqlglot
from sqlglot import exp


def _literal_value(expression):
    if isinstance(expression, exp.Literal):
        if expression.is_int:
            return int(expression.this)
        if expression.is_number:
            return float(expression.this)
        if expression.is_string:
            return expression.this
    if isinstance(expression, exp.Boolean):
        return expression.this
    if isinstance(expression, exp.Null):
        return None
    return None


def _simple_where_equalities(expression):
    if isinstance(expression, exp.And):
        left = _simple_where_equalities(expression.left)
        right = _simple_where_equalities(expression.right)
        if left is None or right is None:
            return None
        return {**left, **right}

    if isinstance(expression, exp.EQ):
        if isinstance(expression.left, exp.Column) and expression.left.table in ("", None):
            right = expression.right
            if isinstance(right, (exp.Literal, exp.Boolean, exp.Null)):
                return {expression.left.name: _literal_value(right)}
    return None


def parse_query(sql):
    parsed = sqlglot.parse_one(sql)
    operation = type(parsed).__name__.upper()

    result = {
        "raw_sql": sql,
        "operation": operation,
        "table": None,
        "columns": [],
        "where_clause": None,
        "where_equalities": {},
    }

    where = parsed.args.get("where")
    if where is not None:
        result["where_clause"] = where.this.sql()
        equalities = _simple_where_equalities(where.this)
        if equalities is not None:
            result["where_equalities"] = equalities

    if operation == "UPDATE":
        table = parsed.find(exp.Table)
        result["table"] = table.name

        set_expressions = parsed.args.get("expressions")
        result["columns"] = [e.this.name for e in set_expressions]

    elif operation == "INSERT":
        schema = parsed.args.get("this")
        result["table"] = schema.this.name
        result["columns"] = [col.name for col in schema.expressions]
        
    elif operation == "DELETE":
        result["table"] = parsed.find(exp.Table).name
        # a DELETE removes whole rows, so no specific columns are "modified"
        result["columns"] = []

    elif operation == "SELECT":
        tables = [t.name for t in parsed.find_all(exp.Table)]
        result["table"] = tables[0] if tables else None
        result["columns"] = sorted({c.name for c in parsed.find_all(exp.Column)})

    else:
        raise ValueError(f"Unsupported operation: {operation}")
    return result
