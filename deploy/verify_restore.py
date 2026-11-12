"""Compose acceptance: migrate/dump/restore ONLY freshly created disposable DBs.

Requires running API/DB containers. Never migrates or dumps the configured app DB.
All connection credentials stay inside the containers; only synthetic data is used.
"""

import subprocess
from uuid import uuid4

COMPOSE = ["docker", "compose", "--env-file", ".env.example"]


def run(*arguments: str, data: bytes | None = None) -> bytes:
    return subprocess.run(
        [*COMPOSE, *arguments], input=data, capture_output=True, check=True
    ).stdout


def sql(statement: str) -> bytes:
    return run(
        "exec",
        "-T",
        "db",
        "sh",
        "-c",
        'exec psql -U "$POSTGRES_USER" -d postgres -At -v ON_ERROR_STOP=1 -c "$1"',
        "sh",
        statement,
    )


def main() -> None:
    source = "sentinel_restore_source_" + uuid4().hex
    target = "sentinel_restore_target_" + uuid4().hex
    created = []
    try:
        for name in (source, target):
            sql(f'CREATE DATABASE "{name}" TEMPLATE template0')
            created.append(name)
        code = """
import sys
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from alembic import command
from alembic.config import Config
from app.core.config import settings
name = sys.argv[1]
assert name.startswith('sentinel_restore_source_')
url = make_url(settings.database_url).difference_update_query(['dbname','database']).set(database=name)
settings.database_url = url.render_as_string(hide_password=False)
engine = create_engine(url)
with engine.connect() as c:
    assert c.scalar(text('SELECT current_database()')) == name
    assert c.scalar(text("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")) == 0
command.upgrade(Config('alembic.ini'), 'head')
with engine.begin() as c:
    c.execute(text("INSERT INTO organizations(name,slug,status) VALUES ('Restore acceptance','restore-acceptance','active')"))
engine.dispose()
"""
        run("exec", "-T", "api", "python", "-c", code, source)
        dump = run(
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'exec pg_dump -U "$POSTGRES_USER" -Fc -d "$1"',
            "sh",
            source,
        )
        assert dump.startswith(b"PGDMP")
        run(
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'exec pg_restore -U "$POSTGRES_USER" --exit-on-error --no-owner -d "$1"',
            "sh",
            target,
            data=dump,
        )
        result = run(
            "exec",
            "-T",
            "db",
            "sh",
            "-c",
            'exec psql -U "$POSTGRES_USER" -d "$1" -At -v ON_ERROR_STOP=1 -c "$2"',
            "sh",
            target,
            "SELECT version_num FROM alembic_version; SELECT count(*) FROM organizations WHERE slug='restore-acceptance';",
        )
        assert result.decode().splitlines() == ["0004_incidents", "1"]
        print(
            "Disposable Compose database migration, custom-format backup and restore verified"
        )
    finally:
        for name in reversed(created):
            sql(f'DROP DATABASE "{name}"')


if __name__ == "__main__":
    main()
