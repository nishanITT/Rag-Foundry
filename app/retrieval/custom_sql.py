"""Parse and compile catalog-scoped PostgreSQL SELECT statements."""

from typing import Any

from pglast import ast, parse_sql, scan
from pglast.stream import RawStream


SAFE_FUNCTIONS = frozenset({
    "count", "sum", "avg", "min", "max", "lower", "upper", "length", "char_length",
    "abs", "round", "ceil", "ceiling", "floor", "trim", "btrim", "ltrim", "rtrim",
    "concat", "concat_ws", "substring", "replace", "date_part", "date_trunc",
    "row_number", "rank", "dense_rank", "lag", "lead", "first_value", "last_value",
})
SAFE_TYPES = frozenset({"text", "varchar", "bpchar", "int2", "int4", "int8", "numeric",
                        "float4", "float8", "bool", "date", "timestamp", "timestamptz"})
SAFE_OPERATORS = frozenset({"+", "-", "*", "/", "%", "=", "<>", "!=", "<", ">", "<=", ">=", "~~", "!~~", "~~*", "!~~*", "||"})
SAFE_NODES = frozenset({
    "SelectStmt", "ResTarget", "ColumnRef", "A_Star", "A_Const", "String", "Integer",
    "Float", "Boolean", "ParamRef", "A_Expr", "BoolExpr", "NullTest", "BooleanTest",
    "CaseExpr", "CaseWhen", "CoalesceExpr", "MinMaxExpr", "FuncCall", "TypeCast",
    "TypeName", "SortBy", "RangeVar", "Alias", "JoinExpr", "RangeSubselect", "SubLink",
    "CommonTableExpr", "WithClause", "WindowDef", "GroupingSet", "List",
})


def _normalize_parameters(sql: str, parameters: Any):
    """Translate only psycopg placeholders, never format user-supplied SQL."""
    output, values = [], []
    named = "%(" in sql
    position = 0
    while position < len(sql):
        if sql.startswith("%%", position):
            output.append("%")
            position += 2
            continue
        if sql.startswith("%(", position):
            end = sql.index(")s", position + 2)
            key = sql[position + 2:end]
            if not key:
                raise ValueError("Missing SQL parameter name")
            position = end + 2
        elif sql.startswith("%s", position):
            if named:
                raise ValueError("Cannot mix SQL parameter styles")
            key = len(values)
            position += 2
        else:
            output.append(sql[position])
            position += 1
            continue
        values.append(parameters[key] if parameters is not None else None)
        output.append("$" + str(len(values)))
    if parameters and not named and len(parameters) != len(values):
        raise ValueError("SQL parameter count does not match configuration")
    statement = "".join(output)
    tokens = [statement[t.start:t.end + 1] for t in scan(statement) if t.name == "PARAM"]
    if tokens != ["$" + str(i + 1) for i in range(len(values))]:
        raise ValueError("SQL parameters must be unquoted placeholders")
    return statement, values


def _parse(sql: str, parameters: Any = None):
    try:
        normalized, values = _normalize_parameters(sql, parameters)
        statements = parse_sql(normalized)
    except Exception as error:
        raise ValueError("Custom SQL or its parameters are invalid") from error
    if len(statements) != 1 or not isinstance(statements[0].stmt, ast.SelectStmt):
        raise ValueError("Custom SQL must contain exactly one SELECT")
    return statements[0].stmt, values


def _validate(node, allowed_tables, ctes=frozenset()):
    if isinstance(node, (tuple, list)):
        for item in node:
            _validate(item, allowed_tables, ctes)
        return
    if not isinstance(node, ast.Node):
        return
    if type(node).__name__ not in SAFE_NODES:
        raise ValueError("Custom SQL contains an unsupported expression")
    if isinstance(node, ast.SelectStmt):
        if node.intoClause or node.lockingClause:
            raise ValueError("Custom SQL must be read-only")
        if node.withClause:
            if node.withClause.recursive:
                raise ValueError("Recursive custom SQL is unsupported")
            for cte in node.withClause.ctes:
                _validate(cte.ctequery, allowed_tables, ctes)
                ctes = ctes | {cte.ctename}
        for field in node:
            if field != "withClause":
                _validate(getattr(node, field), allowed_tables, ctes)
        return
    if isinstance(node, ast.RangeVar):
        if node.catalogname or node.schemaname not in {None, "public"}:
            raise ValueError("Custom SQL may read only authorized workspace catalog tables")
        if node.schemaname is None and node.relname in ctes:
            return
        if allowed_tables is not None and node.relname not in allowed_tables:
            raise ValueError("Custom SQL may read only authorized workspace catalog tables")
        node.schemaname = "public"
        node.inh = False
    if isinstance(node, ast.FuncCall):
        parts = [part.sval for part in node.funcname]
        if parts[-1] not in SAFE_FUNCTIONS or (len(parts) != 1 and parts[:-1] != ["pg_catalog"]):
            raise ValueError("Custom SQL function is not allowed")
        node.funcname = (ast.String(sval="pg_catalog"), ast.String(sval=parts[-1]))
    if isinstance(node, ast.TypeName):
        parts = [part.sval for part in node.names]
        if parts[-1] not in SAFE_TYPES or (len(parts) != 1 and parts[:-1] != ["pg_catalog"]):
            raise ValueError("Custom SQL cast type is not allowed")
        node.names = (ast.String(sval="pg_catalog"), ast.String(sval=parts[-1]))
    if isinstance(node, ast.A_Expr) and node.name:
        if len(node.name) != 1 or node.name[0].sval not in SAFE_OPERATORS:
            raise ValueError("Custom SQL operator is not allowed")
    for field in node:
        _validate(getattr(node, field), allowed_tables, ctes)


def validate_select(sql: str) -> None:
    tree, _ = _parse(sql)
    _validate(tree, None)


def compile_select(sql: str, parameters: Any, allowed_tables: set[str]):
    tree, values = _parse(sql, parameters if parameters is not None else ())
    _validate(tree, allowed_tables)
    statement = RawStream()(tree)
    output, bound, offset = [], [], 0
    for token in scan(statement):
        if token.name == "PARAM":
            index = int(statement[token.start + 1:token.end + 1]) - 1
            if not 0 <= index < len(values):
                raise ValueError("SQL parameter is not configured")
            output.append(statement[offset:token.start].replace("%", "%%"))
            output.append("%s")
            bound.append(values[index])
            offset = token.end + 1
    tail = statement[offset:]
    output.append(tail.replace("%", "%%") if bound else tail)
    return "".join(output), tuple(bound) or None
