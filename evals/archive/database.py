import sqlite3
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

from evals.archive.models import Base


def _foreign_keys(connection: sqlite3.Connection, _) -> None:
    connection.execute("PRAGMA foreign_keys=ON")


def database_engine(database: Path, *, read_only: bool = False) -> Engine:
    url = sa.URL.create(
        "sqlite",
        database=database.resolve().as_uri() if read_only else str(database),
        query={"mode": "ro", "uri": "true"} if read_only else {},
    )
    engine = sa.create_engine(url, poolclass=NullPool)
    event.listen(engine, "connect", _foreign_keys)
    return engine


def alembic_config(connection: Connection | None = None) -> Config:
    config = Config(str(Path(__file__).with_name("alembic.ini")))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def upgrade_database(connection: Connection) -> None:
    command.upgrade(alembic_config(connection), "head")


def validate_database(connection: Connection) -> None:
    config = alembic_config(connection)
    context = MigrationContext.configure(connection, opts={"compare_type": True})
    head = ScriptDirectory.from_config(config).get_current_head()
    if context.get_current_heads() != (head,):
        raise ValueError("unsupported analysis database revision; rebuild the index")
    if compare_metadata(context, Base.metadata):
        raise ValueError("analysis database schema differs from its migration")
    if set(sa.inspect(connection).get_view_names()) != {
        "trial_results",
        "results",
        "matched_guitar",
    }:
        raise ValueError("analysis database views differ from its migration")


def results_view(connection: Connection, *, include_mocks: bool = False) -> sa.Table:
    return sa.Table(
        "trial_results" if include_mocks else "results",
        sa.MetaData(),
        autoload_with=connection,
    )
