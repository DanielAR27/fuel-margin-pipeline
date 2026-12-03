"""Run sql/01_raw.sql -> 02_staging.sql -> 03_marts.sql against a local DuckDB file."""
import sys
from pathlib import Path

import duckdb

DB = Path("data/warehouse.duckdb")
con = duckdb.connect(str(DB))
for f in sorted(Path("sql").glob("0*.sql")):
    print(f"-> {f.name}")
    con.execute(f.read_text(encoding="utf-8"))

print("\nRows per table:")
for schema, name in con.sql(
    "SELECT table_schema, table_name FROM information_schema.tables "
    "WHERE table_schema IN ('raw','staging','marts') ORDER BY 1,2"
).fetchall():
    n = con.sql(f"SELECT COUNT(*) FROM {schema}.{name}").fetchone()[0]
    print(f"  {schema}.{name:<22}{n:>12,}")

# Publish ONLY the marts tables to a separate file for the agent.
# Locally this plays the role of the Snowflake read-only role on the MARTS schema:
# the agent cannot see raw or staging data because it is not in this file.
MARTS_DB = Path("data/marts.duckdb")
con.close()
MARTS_DB.unlink(missing_ok=True)
con = duckdb.connect(str(DB))
con.execute(f"ATTACH '{MARTS_DB.as_posix()}' AS agent_db")
tables = [r[0] for r in con.sql(
    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'marts' AND table_catalog = 'warehouse'"
).fetchall()]
for t in tables:
    con.execute(f"CREATE TABLE agent_db.main.{t} AS SELECT * FROM marts.{t}")
con.execute("DETACH agent_db")
con.close()
print(f"\nPublished {len(tables)} marts tables -> {MARTS_DB}")
