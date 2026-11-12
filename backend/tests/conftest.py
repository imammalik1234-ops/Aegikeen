from collections.abc import Generator
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from test_migrations import BACKEND, temporary_database_url, upgrade_verified_database

from app.core.config import settings


@pytest.fixture(scope="session")
def domain_engine() -> Generator[Engine, None, None]:
    """Migrate only a fresh, identity-verified database; never the configured schema."""
    admin = create_engine(settings.database_url, isolation_level="AUTOCOMMIT")
    name = f"sentinel_test_{uuid4().hex}"
    url = temporary_database_url(settings.database_url, name)
    engine = create_engine(url)
    created = False
    original_url = settings.database_url
    try:
        with admin.connect() as connection:
            assert int(connection.scalar(text("SHOW server_version_num"))) // 10000 == 17
            connection.exec_driver_sql(f'CREATE DATABASE "{name}" TEMPLATE template0')
        created = True
        settings.database_url = url.render_as_string(hide_password=False)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == name
            assert inspect(connection).get_table_names() == []
        config = Config(str(BACKEND / "alembic.ini"))
        command.upgrade(config, "0001_baseline")
        with engine.connect() as connection:
            assert inspect(connection).get_table_names() == ["alembic_version"]
        upgrade_verified_database(engine, name, config)
        settings.database_url = original_url
        yield engine
    finally:
        settings.database_url = original_url
        engine.dispose()
        try:
            if created:
                with admin.connect() as connection:
                    connection.exec_driver_sql(f'DROP DATABASE "{name}" WITH (FORCE)')
        finally:
            admin.dispose()
