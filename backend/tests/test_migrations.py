import importlib.util
import subprocess
import sys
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
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.db import models
from app.db.base import Base
from app.db.models import __all__ as domain_models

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
    assert options["compare_server_default"] is True
    assert options["literal_binds"] is True


@pytest.mark.parametrize("remove_registry", [False, True])
def test_alembic_registration_in_fresh_process(remove_registry: bool) -> None:
    code = """
import sys
from pathlib import Path
from unittest.mock import Mock
from alembic.config import Config
import alembic
from app.db.base import Base
assert not Base.metadata.tables, 'metadata was populated before loading env.py'
environment = Path(sys.argv[1])
context = Mock()
context.config = Config(str(environment.parent.parent / 'alembic.ini'))
context.is_offline_mode.return_value = True
context.begin_transaction.return_value = __import__('io').StringIO()
alembic.context = context
source = environment.read_text()
if sys.argv[2] == 'True':
    source = '\\n'.join(line for line in source.splitlines()
                       if not line.startswith('from app.db import models'))
exec(compile(source, str(environment), 'exec'), {'__name__': 'isolated_migration_environment'})
expected = {'organizations', 'users', 'memberships', 'security_sources',
            'source_credentials', 'ingestion_batches', 'security_events', 'outbox_jobs',
            'incidents', 'incident_alerts', 'incident_activities'}
assert set(context.configure.call_args.kwargs['target_metadata'].tables) == expected
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(BACKEND / "migrations/env.py"), str(remove_registry)],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    if remove_registry:
        assert result.returncode != 0
        assert "AssertionError" in result.stderr
    else:
        assert result.returncode == 0, result.stderr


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
            connection.exec_driver_sql(f'CREATE DATABASE "{name}" TEMPLATE template0')
        created = True
        # Include the previously dangerous query selector in the real PostgreSQL cycle.
        conflicting = admin_engine.url.update_query_dict(
            {"dbname": admin_engine.url.database or ""}
        )
        url = temporary_database_url(conflicting.render_as_string(hide_password=False), name)
        monkeypatch.setattr(settings, "database_url", url.render_as_string(hide_password=False))
        test_engine = create_engine(url)
        config = migration_config()
        with test_engine.connect() as connection:
            assert connection.scalar(text("SELECT current_database()")) == name
            assert inspect(connection).get_table_names() == []
            assert MigrationContext.configure(connection).get_current_revision() is None
        command.upgrade(config, "0001_baseline")
        with test_engine.connect() as connection:
            assert inspect(connection).get_table_names() == ["alembic_version"]
        upgrade_verified_database(test_engine, name, config)
        with test_engine.connect() as connection:
            assert MigrationContext.configure(connection).get_current_revision() == "0004_incidents"
            assert set(inspect(connection).get_table_names()) == {
                "alembic_version",
                *Base.metadata.tables,
            }
            assert len(domain_models) == 11
            assert int(connection.scalar(text("SHOW server_version_num"))) // 10000 == 17
        command.check(config)
        command.downgrade(config, "0003_core_checks")
        with test_engine.connect() as connection:
            assert not {"incidents", "incident_alerts", "incident_activities"} & set(
                inspect(connection).get_table_names()
            )
        upgrade_verified_database(test_engine, name, config)
        command.check(config)
        command.downgrade(config, "0002_core_domain")
        with test_engine.connect() as connection:
            checks = {
                c["name"]
                for table in ("source_credentials", "outbox_jobs")
                for c in inspect(connection).get_check_constraints(table)
            }
            assert not checks & {
                "ck_source_credentials_scope_elements",
                "ck_outbox_jobs_processing_worker",
                "ck_outbox_jobs_completed_timestamp",
                "ck_outbox_jobs_pending_attempts",
            }
        # Exercise an upgrade from real 0002 data, including rollback on invalid rows.
        with test_engine.begin() as connection:

            def insert(model, **values):
                return connection.scalar(
                    model.__table__.insert().values(**values).returning(model.id)
                )

            organization = insert(
                models.Organization, name="Migration", slug="migration", status="active"
            )
            source = insert(
                models.SecuritySource,
                organization_id=organization,
                name="source",
                source_type="agent",
                status="active",
            )
            batch = insert(
                models.IngestionBatch,
                organization_id=organization,
                source_id=source,
                idempotency_key="migration",
                request_hash=b"request",
                status="duplicate",
                received_count=0,
                accepted_count=0,
                duplicate_count=0,
                response_snapshot={},
            )
            credential = insert(
                models.SourceCredential,
                organization_id=organization,
                source_id=source,
                credential_prefix="hint",
                credential_hash=b"digest",
                scopes=[None],
            )
            job = insert(
                models.OutboxJob,
                organization_id=organization,
                ingestion_batch_id=batch,
                job_type="event_batch.process",
                dedupe_key=str(batch),
                status="completed",
                max_attempts=5,
            )
        with pytest.raises(IntegrityError) as error:
            command.upgrade(config, "head")
        assert error.value.orig.diag.constraint_name == "ck_source_credentials_scope_elements"
        with test_engine.begin() as connection:
            connection.execute(
                models.SourceCredential.__table__.update()
                .where(models.SourceCredential.id == credential)
                .values(scopes=["custom:scope"])
            )
        with pytest.raises(IntegrityError) as error:
            command.upgrade(config, "head")
        assert error.value.orig.diag.constraint_name == "ck_outbox_jobs_completed_timestamp"
        with test_engine.begin() as connection:
            assert (
                MigrationContext.configure(connection).get_current_revision() == "0002_core_domain"
            )
            assert "ck_source_credentials_scope_elements" not in {
                c["name"] for c in inspect(connection).get_check_constraints("source_credentials")
            }
            connection.execute(
                models.OutboxJob.__table__.update()
                .where(models.OutboxJob.id == job)
                .values(completed_at=text("now()"))
            )
        command.upgrade(config, "head")
        with test_engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT credential_hash FROM source_credentials WHERE id=:id"),
                    {"id": credential},
                )
                == b"digest"
            )
            assert (
                connection.scalar(
                    text("SELECT ingestion_batch_id FROM outbox_jobs WHERE id=:id"), {"id": job}
                )
                == batch
            )
        command.check(config)
        command.downgrade(config, "0001_baseline")
        with test_engine.connect() as connection:
            assert inspect(connection).get_table_names() == ["alembic_version"]
            # Table removal must also remove all domain indexes and constraints.
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' "
                        "AND tablename <> 'alembic_version'"
                    )
                )
                == 0
            )
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_constraint c "
                        "JOIN pg_class t ON t.oid = c.conrelid "
                        "JOIN pg_namespace n ON n.oid = t.relnamespace "
                        "WHERE n.nspname = 'public' AND t.relname <> 'alembic_version'"
                    )
                )
                == 0
            )
        command.downgrade(config, "base")
        with test_engine.connect() as connection:
            assert MigrationContext.configure(connection).get_current_revision() is None
        upgrade_verified_database(test_engine, name, config)
        with test_engine.connect() as connection:
            assert connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one() == ("0004_incidents")
        command.check(config)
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
