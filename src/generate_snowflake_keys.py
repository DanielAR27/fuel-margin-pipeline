"""Generate key pairs for the two Snowflake service users and fill in the setup SQL.

Creates (once, never overwrites):
    ~/.snowflake/keys/pipeline_svc.p8 + .pub
    ~/.snowflake/keys/agent_svc.p8    + .pub
Private keys stay OUTSIDE the repo. Only the public keys go to Snowflake.

Then writes build/00_setup_account_FILLED.sql: snowflake/00_setup_account.sql
with the public keys inserted, ready to paste into a Snowsight worksheet.

Usage:
    python src/generate_snowflake_keys.py
"""
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

ROOT = Path(__file__).resolve().parents[1]
KEY_DIR = Path.home() / ".snowflake" / "keys"
USERS = {"pipeline_svc": "<PIPELINE_SVC_PUBLIC_KEY>", "agent_svc": "<AGENT_SVC_PUBLIC_KEY>"}


def ensure_key(name: str) -> str:
    """Create the key pair if missing; return the public key body (no BEGIN/END lines)."""
    private, public = KEY_DIR / f"{name}.p8", KEY_DIR / f"{name}.pub"
    if not private.exists():
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        private.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                              serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
        public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                         serialization.PublicFormat.SubjectPublicKeyInfo))
        print(f"created {private}")
    else:
        print(f"exists  {private}")
    return "".join(line for line in public.read_text().splitlines() if "-----" not in line)


def main():
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    sql = (ROOT / "snowflake" / "00_setup_account.sql").read_text(encoding="utf-8")
    for name, placeholder in USERS.items():
        sql = sql.replace(placeholder, ensure_key(name))
    out = ROOT / "build" / "00_setup_account_FILLED.sql"
    out.parent.mkdir(exist_ok=True)
    out.write_text(sql, encoding="utf-8")
    print(f"\nPaste {out.relative_to(ROOT)} into a Snowsight worksheet and Run All (as ACCOUNTADMIN).")
    print("Then add to .env:")
    for name in USERS:
        env = "SNOWFLAKE_PIPELINE_KEY" if name == "pipeline_svc" else "SNOWFLAKE_AGENT_KEY"
        print(f"  {env}={(KEY_DIR / f'{name}.p8').as_posix()}")


if __name__ == "__main__":
    main()
