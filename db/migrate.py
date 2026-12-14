"""Apply plain-SQL migrations in db/migrations/ in filename order, each once, each in a transaction.

Usage: uv run python -m db.migrate [--test]
"""

import sys
from pathlib import Path

import psycopg

from db.connection import connect

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def pending(conn: psycopg.Connection) -> list[Path]:
    conn.execute(
        """
        create table if not exists public.schema_migrations (
          name text primary key,
          applied_at timestamptz not null default now()
        )
        """
    )
    done = {row[0] for row in conn.execute("select name from public.schema_migrations")}
    return [p for p in sorted(MIGRATIONS_DIR.glob("*.sql")) if p.name not in done]


def migrate(conn: psycopg.Connection) -> list[str]:
    applied = []
    with conn.transaction():
        todo = pending(conn)
    for path in todo:
        with conn.transaction():
            conn.execute(path.read_text())
            conn.execute("insert into public.schema_migrations (name) values (%s)", (path.name,))
        applied.append(path.name)
    return applied


def main() -> None:
    test = "--test" in sys.argv
    with connect(test=test) as conn:
        applied = migrate(conn)
    print(f"Applied {len(applied)} migration(s)" + (f": {', '.join(applied)}" if applied else ""))


if __name__ == "__main__":
    main()
