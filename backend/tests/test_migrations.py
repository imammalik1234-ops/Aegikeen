import importlib.util
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects.postgresql.psycopg import PGDialect_psycopg
from sqlalchemy.engine import URL, Engine, make_url

from app.core.config import settings
from app.db.base import Base

BACKEND = Path(__file__).resolve().parents[1]


def migration_config() -> Config:
    return Config(str(BACKEND / "alembic.ini"))


def temporary_database_url(configured_url: str, name: str) -> URL:
    # Psycopg query arguments override URL path components. Never inherit selectors.
    url = make_url(configured_url).difference_update_query(["dbname", "database"])
    return url.set(database=name)


def upgrade_verified_database(engine: Engine, name: str, config: Config) -> None:
    with engine.connect() as connection:
        actual = connection.scalar(text("SELECT current_database()"))
        if actual != name:
            raise RuntimeError(f"Refusing migrations: expected database {name!r}, got {actual!r}")
    command.upgrade(config, "head")


@pytest.mark.parametrize("selector", ["dbname", "database"])
def test_temporary_url_removes_conflicting_database_selectors(selector: str) -> None:
    url = temporary_database_url(
        f"postgresql+psycopg://user:password@localhost/app?{selector}=app&sslmode=prefer",
        "sentinel_test_example",
    )
    assert url.database == "sentinel_test_example"
    assert "dbname" not in url.query and "database" not in url.query
    _, arguments = PGDialect_psycopg().create_connect_args(url)
    assert arguments["dbname"] == "sentinel_test_example"
    assert arguments["sslmode"] == "prefer"


@pytest.mark.parametrize("actual", ["application_database", "sentinel_test_example"])
def test_effective_database_identity_checked_before_upgrade(
    monkeypatch: pytest.MonkeyPatch, actual: str
) -> None:
    engine = MagicMock(spec=Engine)
    connection = engine.connect.return_value.__enter__.return_value
    connection.scalar.return_value = actual
    upgrade = Mock()
    monkeypatch.setattr(command, "upgrade", upgrade)
    config = migration_config()
    if actual == "sentinel_test_example":
        upgrade_verified_database(engine, "sentinel_test_example", config)
        upgrade.assert_called_once_with(config, "head")
    else:
        with pytest.raises(RuntimeError, match="Refusing migrations"):
            upgrade_verified_database(engine, "sentinel_test_example", config)
        upgrade.assert_not_called()
    assert str(connection.scalar.call_args.args[0]) == "SELECT current_database()"
    engine.connect.return_value.__exit__.assert_called_once()


def test_environment_uses_settings_and_shared_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    context = Mock()
    context.config = migration_config()
    context.is_offline_mode.return_value = True
    context.begin_transaction.return_value = StringIO()
    monkeypatch.setattr("alembic.context", context)
    # Percent signs must be passed directly, without ConfigParser interpolation.
    url = "postgresql+psycopg://user:p%25ss@localhost/test"
    monkeypatch.setattr(settings, "database_url", url)
    spec = importlib.util.spec_from_file_location(
        "migration_environment", BACKEND / "migrations/env.py"
    )
    assert spec is not None and spec.loader is not None
    environment = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(environment)
    assert environment.target_metadata is Base.metadata
    options = context.configure.call_args.kwargs
    assert options["url"] == url
    assert options["target_metadata"] is Base.metadata
    assert options["compare_type"] is True
    assert options["literal_binds"] is True


def test_offline_upgrade_and_downgrade_from_another_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    config = migration_config()
    config.output_buffer = StringIO()
    command.upgrade(config, "head", sql=True)
    assert "0001_baseline" in config.output_buffer.getvalue()
    config.output_buffer = StringIO()
    command.downgrade(config, "0001_baseline:base", sql=True)
    assert "DELETE FROM alembic_version" in config.output_buffer.getvalue()


def test_revision_template(tmp_path: Path) -> None:
    config = migration_config()
    versions = tmp_path / "versions"
    versions.mkdir()
    config.set_main_option("version_locations", str(versions))
    revision = command.revision(config, message="template smoke test")
    assert revision is not None
    compile(Path(revision.path).read_text(), revision.path, "exec")


@pytest.mark.postgres
def test_postgres_migration_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    # Never migrate the configured database: use it only to create a unique disposable database.
    admin_engine = create_engine(settings.database_url, isolation_level="AUTOCOMMIT")
    name = f"sentinel_test_{uuid4().hex}"
    test_engine = None
    created = False
    try:
        with admin_engine.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
        created = True
        # Include the previously dangerous query selector in the real PostgreSQL cycle.
        conflicting = admin_engine.url.update_query_dict(
            {"dbname": admin_engine.url.database or ""}
        )
        url = temporary_database_url(conflicting.render_as_string(hide_password=False), name)
        monkeypatch.setattr(settings, "database_url", url.render_as_string(hide_password=False))
        test_engine = create_engine(url)
        config = migration_config()
        upgrade_verified_database(test_engine, name, config)
        with test_engine.connect() as connection:
            assert MigrationContext.configure(connection).get_current_revision() == "0001_baseline"
            assert inspect(connection).get_table_names() == ["alembic_version"]
        command.check(config)
        command.downgrade(config, "base")
        with test_engine.connect() as connection:
            assert MigrationContext.configure(connection).get_current_revision() is None
        upgrade_verified_database(test_engine, name, config)
        with test_engine.connect() as connection:
            assert connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one() == ("0001_baseline")
    finally:
        try:
            if test_engine is not None:
                test_engine.dispose()
        finally:
            try:
                if created:
                    with admin_engine.connect() as connection:
                        connection.exec_driver_sql(f'DROP DATABASE "{name}" WITH (FORCE)')
            finally:
                admin_engine.dispose()
