"""Run the Time Travel + zero-copy clone demo and print each step with its timing.

Usage:
    python src/demo_snowflake.py
"""
import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from snowflake.connector.util_text import split_statements  # noqa: E402
from snowflake_conn import connect  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def main():
    sql = (ROOT / "snowflake" / "04_demo_time_travel_clone.sql").read_text(encoding="utf-8")
    con = connect("pipeline")
    cur = con.cursor()
    # One statement at a time, so each step shows its own duration.
    for statement, _ in split_statements(io.StringIO(sql), remove_comments=True):
        q = " ".join(statement.split())
        if not q:
            continue
        t0 = time.time()
        cur.execute(statement)
        elapsed = f"{time.time() - t0:5.1f}s"
        head = q.split()[0].upper()
        if head == "SELECT" and cur.description:
            cols = [d[0].lower() for d in cur.description]
            for row in cur.fetchall():
                print(f"[{elapsed}] " + " | ".join(f"{c}={v}" for c, v in zip(cols, row)))
        elif head == "SHOW":
            cols = [d[0].lower() for d in cur.description]
            for row in cur.fetchall():
                r = dict(zip(cols, row))
                print(f"[{elapsed}] 5. SHOW TABLES HISTORY -> name={r['name']} dropped_on={r['dropped_on']}")
        elif head != "SET":
            print(f"[{elapsed}]    {q[:90]}")
    con.close()


if __name__ == "__main__":
    main()
