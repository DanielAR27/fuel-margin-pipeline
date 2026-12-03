"""Run snowflake/01_raw.sql -> 02_staging.sql -> 03_marts.sql as PIPELINE_ROLE.

Prints what COPY INTO loaded, row counts per table, and the elapsed time.

Usage:
    python src/build_snowflake.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from snowflake_conn import connect  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FILES = ["01_raw.sql", "02_staging.sql", "03_marts.sql"]


def main():
    con = connect("pipeline")
    start = time.time()
    for name in FILES:
        t0 = time.time()
        sql = (ROOT / "snowflake" / name).read_text(encoding="utf-8")
        for cur in con.execute_string(sql, remove_comments=True):
            text = (cur.query or "").lstrip().upper()
            if text.startswith("COPY INTO"):
                rows = cur.fetchall()
                loaded = [r for r in rows if r[1] == "LOADED"]
                table = cur.query.split()[2]
                if rows and len(rows[0]) > 1:
                    print(f"   {table}: {len(loaded)} files loaded, {sum(r[3] for r in loaded):,} rows")
                else:
                    print(f"   {table}: nothing new to load")
        print(f"-> {name} ({time.time() - t0:.1f}s)")

    print("\nRows per table:")
    cur = con.cursor()
    for schema in ("RAW", "STAGING", "MARTS"):
        for (table,) in cur.execute(
            f"SELECT table_name FROM FUEL_MARGIN.INFORMATION_SCHEMA.TABLES "
            f"WHERE table_schema = '{schema}' ORDER BY 1").fetchall():
            n = cur.execute(f"SELECT COUNT(*) FROM FUEL_MARGIN.{schema}.{table}").fetchone()[0]
            print(f"  {schema.lower()}.{table.lower():<22}{n:>12,}")
    print(f"\nTotal: {time.time() - start:.0f}s")
    con.close()


if __name__ == "__main__":
    main()
