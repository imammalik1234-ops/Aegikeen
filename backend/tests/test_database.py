import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import Column, Integer, MetaData, Table, UniqueConstraint, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.db import session as database
from app.db.base import Base


def test_database_import_does_not_connect() -> None:
    code = """
from unittest.mock import patch
from sqlalchemy.engine import Engine
from sqlalchemy.pool import Pool
with patch.object(Engine, "connect", side_effect=AssertionError("connection on import")), \\
     patch.object(Pool, "connect", side_effect=AssertionError("checkout on import")), \\
     patch("psycopg.connect", side_effect=AssertionError("DBAPI connection on import")):
    import app.db.session
    with app.db.session.SessionLocal():
        pass
"""
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        check=True,
    )


def test_base_metadata_and_constraint_names() -> None:
    assert isinstance(Base.metadata, MetaData)
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    table = Table(
        "example", metadata, Column("id", Integer, primary_key=True), UniqueConstraint("id")
    )
    assert table.primary_key.name == "pk_example"
    assert {constraint.name for constraint in table.constraints} == {"pk_example", "uq_example_id"}


def test_engine_and_session_are_lazy(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = Mock(side_effect=AssertionError("Unexpected database connection"))
    monkeypatch.setattr(database.engine.dialect, "connect", connect)
    assert (
        database.engine.url.render_as_string(hide_password=False) == database.settings.database_url
    )
    assert database.engine.pool._pre_ping is True
    with database.SessionLocal() as session:
        assert isinstance(session, Session)
        assert session.get_bind() is database.engine
        assert session.autoflush is False
        assert session.expire_on_commit is False
    connect.assert_not_called()


@pytest.mark.parametrize("failed", [False, True])
def test_session_dependency_closes_on_success_and_failure(
    monkeypatch: pytest.MonkeyPatch, failed: bool
) -> None:
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE lifecycle (id INTEGER)"))
    session = sessionmaker(bind=engine)()
    close = Mock(wraps=session.close)
    monkeypatch.setattr(session, "close", close)
    factory = Mock(return_value=session)
    monkeypatch.setattr(database, "SessionLocal", factory)
    dependency = database.get_session()
    try:
        assert next(dependency) is session
        session.execute(text("INSERT INTO lifecycle (id) VALUES (1)"))
        if failed:
            with pytest.raises(RuntimeError, match="unit of work failed"):
                dependency.throw(RuntimeError("unit of work failed"))
        else:
            with pytest.raises(StopIteration):
                next(dependency)
        factory.assert_called_once_with()
        close.assert_called_once_with()
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM lifecycle")) == 0
    finally:
        dependency.close()
        session.close()
        engine.dispose()


def test_session_dependency_uses_distinct_sessions() -> None:
    first = database.get_session()
    second = database.get_session()
    try:
        assert next(first) is not next(second)
    finally:
        first.close()
        second.close()
