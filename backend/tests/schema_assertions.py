"""Compare migration DDL to metadata using PostgreSQL's own SQL normalization."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import MetaData, UniqueConstraint, inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.schema import CreateIndex, CreateTable

from app.db.base import Base


def assert_schema_matches_metadata(connection: Connection) -> None:
    context = MigrationContext.configure(
        connection, opts={"compare_type": True, "compare_server_default": True}
    )
    assert compare_metadata(context, Base.metadata) == []
    inspector = inspect(connection)
    # pg_temp references are transaction-scoped test objects, never application tables.
    # PostgreSQL parses both definitions with the same types, normalizing casts,
    # parentheses, IN/ANY and whitespace instead of comparing handwritten SQL strings.
    connection.exec_driver_sql("CREATE TEMP TABLE schema_comparison_anchor (id integer)")
    for table in Base.metadata.sorted_tables:
        reference = table.to_metadata(MetaData(), name=f"expected_{table.name}", schema="pg_temp")
        connection.execute(CreateTable(reference, include_foreign_key_constraints=[]))
        for index in reference.indexes:
            connection.execute(CreateIndex(index))

        def checks(relation: str) -> dict[str, str]:
            return dict(
                connection.execute(
                    text(
                        "SELECT conname, pg_get_constraintdef(oid, true) FROM pg_constraint "
                        "WHERE conrelid = to_regclass(:relation) AND contype = 'c'"
                    ),
                    {"relation": relation},
                ).all()
            )

        def indexes(relation: str) -> dict[str, tuple]:
            rows = connection.execute(
                text(
                    "SELECT ci.relname, i.indisunique, am.amname, "
                    "ARRAY(SELECT pg_get_indexdef(i.indexrelid, k, true) "
                    "FROM generate_series(1, i.indnkeyatts) AS k), "
                    "pg_get_expr(i.indpred, i.indrelid, true) "
                    "FROM pg_index i JOIN pg_class ci ON ci.oid = i.indexrelid "
                    "JOIN pg_am am ON am.oid = ci.relam "
                    "WHERE i.indrelid = to_regclass(:relation)"
                ),
                {"relation": relation},
            )
            return {row[0]: tuple(row[1:]) for row in rows}

        assert checks(f"public.{table.name}") == checks(f"pg_temp.{reference.name}"), table.name
        # Includes key order, DESC direction, uniqueness, access method and full predicates.
        assert indexes(f"public.{table.name}") == indexes(f"pg_temp.{reference.name}"), table.name
        assert inspector.get_pk_constraint(table.name)["constrained_columns"] == [
            column.name for column in table.primary_key.columns
        ]
        assert {
            c.name: [col.name for col in c.columns]
            for c in table.constraints
            if isinstance(c, UniqueConstraint)
        } == {c["name"]: c["column_names"] for c in inspector.get_unique_constraints(table.name)}
        actual_fks = {fk["name"]: fk for fk in inspector.get_foreign_keys(table.name)}
        assert set(actual_fks) == {fk.name for fk in table.foreign_key_constraints}
        for fk in table.foreign_key_constraints:
            actual = actual_fks[fk.name]
            assert actual["constrained_columns"] == fk.column_keys
            assert actual["referred_table"] == fk.referred_table.name
            assert actual["referred_columns"] == [element.column.name for element in fk.elements]
            assert actual["options"].get("ondelete", "NO ACTION") == (fk.ondelete or "NO ACTION")
            assert actual["options"].get("onupdate", "NO ACTION") == (fk.onupdate or "NO ACTION")
