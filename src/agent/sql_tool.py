"""Read-only SQL tools used by the agent: one for Snowflake, one for local DuckDB.

Both expose the same interface (run, describe_schema, date_range, dialect, label),
so the agent does not care which one it talks to.

Defense in depth, so a wrong (or manipulated) model output cannot do damage:

Snowflake (SnowflakeReadOnlySQL), user AGENT_SVC with role AGENT_READONLY:
  1. The role only has USAGE on the MARTS schema and SELECT on its tables:
     RAW and STAGING are invisible, and nothing can be written or dropped.
  2. The user has STATEMENT_TIMEOUT_IN_SECONDS = 30 (set in Snowflake).
  3. Every query is tagged (QUERY_TAG) so it can be audited in QUERY_HISTORY.
DuckDB (DuckDBReadOnlySQL):
  1. The database file only contains the marts tables (no raw/staging data).
  2. The connection is read_only; external access is disabled and the config locked.
Both:
  - Only a single SELECT (or WITH ... SELECT) statement is accepted.
  - Results are capped at MAX_ROWS.
"""
import datetime as dt
import decimal
import io
import threading
from pathlib import Path

MAX_ROWS = 200
TIMEOUT_S = 20  # DuckDB only; Snowflake enforces its own per-user timeout
QUERY_TAG = "fuel-margin-agent"


def _jsonable(v):
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, float):
        return round(v, 6)
    return v


def _result(columns, rows) -> dict:
    return {
        "columns": [c.lower() for c in columns],
        "rows": [[_jsonable(v) for v in r] for r in rows[:MAX_ROWS]],
        "truncated": len(rows) > MAX_ROWS,
    }


def _format_schema(rows) -> str:
    out, current = [], None
    for table, col, typ in rows:
        table, col = table.lower(), col.lower()
        if table != current:
            out.append(f"\n{table}:")
            current = table
        out.append(f"  - {col} ({typ})")
    return "\n".join(out).strip()


class SnowflakeReadOnlySQL:
    dialect = "Snowflake SQL"

    def __init__(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from snowflake_conn import connect

        self.con = connect("agent")
        self.con.cursor().execute(f"ALTER SESSION SET QUERY_TAG = '{QUERY_TAG}'")
        account = self.con.account
        self.label = f"Snowflake {account} | role AGENT_READONLY (SELECT on MARTS only)"

    def run(self, sql: str) -> dict:
        from snowflake.connector import Error
        from snowflake.connector.util_text import split_statements

        statements = [s for s, _ in split_statements(io.StringIO(sql), remove_comments=True) if s.strip()]
        if len(statements) != 1:
            return {"error": "Send exactly one SQL statement."}
        first_word = statements[0].lstrip("( \n\t").split(None, 1)[0].upper()
        if first_word not in ("SELECT", "WITH"):
            return {"error": "Only SELECT queries are allowed."}
        cur = self.con.cursor()
        try:
            cur.execute(statements[0])
            columns = [d[0] for d in cur.description]
            rows = cur.fetchmany(MAX_ROWS + 1)
        except Error as e:
            return {"error": str(e).splitlines()[-1]}
        finally:
            cur.close()  # release any result chunks still downloading in the background
        return _result(columns, rows)

    def describe_schema(self) -> str:
        rows = self.con.cursor().execute(
            "SELECT table_name, column_name, data_type FROM FUEL_MARGIN.INFORMATION_SCHEMA.COLUMNS "
            "WHERE table_schema = 'MARTS' ORDER BY table_name, ordinal_position"
        ).fetchall()
        return _format_schema(rows)

    def date_range(self) -> tuple:
        return self.con.cursor().execute("SELECT MIN(date_id), MAX(date_id) FROM DIM_DATE").fetchone()


class DuckDBReadOnlySQL:
    dialect = "DuckDB SQL"

    def __init__(self, db_path: Path):
        import duckdb

        self.duckdb = duckdb
        self.con = duckdb.connect(str(db_path), read_only=True,
                                  config={"enable_external_access": False})
        self.con.execute("SET lock_configuration = true")
        self.label = f"local DuckDB {db_path.name} (read-only, marts only)"

    def run(self, sql: str) -> dict:
        duckdb = self.duckdb
        try:
            statements = duckdb.extract_statements(sql)
        except duckdb.Error as e:
            return {"error": f"SQL parse error: {e}"}
        if len(statements) != 1:
            return {"error": "Send exactly one SQL statement."}
        if statements[0].type != duckdb.StatementType.SELECT:
            return {"error": "Only SELECT queries are allowed."}

        timer = threading.Timer(TIMEOUT_S, self.con.interrupt)
        timer.start()
        try:
            cur = self.con.execute(sql)
            columns = [d[0] for d in cur.description]
            rows = cur.fetchmany(MAX_ROWS + 1)
        except duckdb.Error as e:
            return {"error": str(e)}
        finally:
            timer.cancel()
        return _result(columns, rows)

    def describe_schema(self) -> str:
        rows = self.con.sql(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position"
        ).fetchall()
        return _format_schema(rows)

    def date_range(self) -> tuple:
        return self.con.sql("SELECT MIN(date_id), MAX(date_id) FROM dim_date").fetchone()
