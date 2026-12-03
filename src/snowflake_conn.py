"""Snowflake connections with key-pair auth (no passwords).

Two service users, two privilege levels:
    connect("pipeline")  -> pipeline_svc / pipeline_role : builds and loads everything
    connect("agent")     -> agent_svc / agent_readonly   : SELECT on marts only
Private keys live outside the repo; their paths come from .env.
"""
import logging
import os
from pathlib import Path

# The optional Arrow result format can be blocked by Windows App Control; the connector
# then falls back to JSON results, which is fine at this scale. Hide that warning.
logging.getLogger("snowflake.connector").setLevel(logging.ERROR)

import snowflake.connector  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]

USERS = {
    "pipeline": ("PIPELINE_SVC", "PIPELINE_ROLE", "SNOWFLAKE_PIPELINE_KEY", None),
    "agent": ("AGENT_SVC", "AGENT_READONLY", "SNOWFLAKE_AGENT_KEY", "MARTS"),
}


def connect(kind: str = "pipeline"):
    load_dotenv(ROOT / ".env")
    user, role, key_env, schema = USERS[kind]
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"],
        user=user,
        role=role,
        authenticator="SNOWFLAKE_JWT",
        private_key_file=os.environ[key_env],
        warehouse="FUEL_MARGIN_WH",
        database="FUEL_MARGIN",
        schema=schema,
    )


if __name__ == "__main__":
    for kind in USERS:
        with connect(kind) as con:
            row = con.cursor().execute(
                "SELECT CURRENT_USER(), CURRENT_ROLE(), CURRENT_WAREHOUSE(), CURRENT_REGION()"
            ).fetchone()
            print(f"{kind:<9} OK -> user={row[0]} role={row[1]} wh={row[2]} region={row[3]}")
