"""Apply SQL migrations in order. Usage: python scripts/migrate.py  (needs DOCINT_DATABASE_URL)"""
import hashlib
import os
import sys
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"


def migrate(url: str, directory: Path = MIGRATIONS) -> list[str]:
    applied_now: list[str] = []
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                     "name TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        done = dict(conn.execute("SELECT name, checksum FROM schema_migrations").fetchall())
        for f in sorted(directory.glob("*.sql")):
            sql = f.read_text()
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if f.name in done:
                if done[f.name] != checksum:
                    raise RuntimeError(f"migration {f.name} was modified after being applied")
                continue
            with conn.transaction():  # each migration is atomic
                conn.execute(sql)
                conn.execute("INSERT INTO schema_migrations (name, checksum) VALUES (%s, %s)", (f.name, checksum))
            applied_now.append(f.name)
    return applied_now


if __name__ == "__main__":
    url = os.environ.get("DOCINT_DATABASE_URL")
    if not url:
        sys.exit("DOCINT_DATABASE_URL is not set")
    print("applied:", migrate(url) or "nothing (up to date)")
