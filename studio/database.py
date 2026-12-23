import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util.exc import CommandError
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

from .migrations.versions.v001_library import schema as legacy_schema
from .migrations.versions.v002_song_versions import schema as legacy_versions_schema


class CorruptLibrary(Exception):
    pass


def data_directory(value: Path | None = None) -> Path:
    path = (
        (value or Path(os.environ.get("RAGA_DATA_DIR", "~/.raga")))
        .expanduser()
        .resolve()
    )
    if any((parent / ".git").exists() for parent in (path, *path.parents)):
        raise ValueError("RAGA_DATA_DIR must be outside a Git checkout")
    return path


def _foreign_keys(connection: sqlite3.Connection, _) -> None:
    connection.execute("PRAGMA foreign_keys=ON")


def database_engine(directory: Path) -> Engine:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (directory / "library.sqlite3").is_symlink():
        raise CorruptLibrary("Symlink library database")
    for name in (
        "audio",
        "results",
        "song_versions",
        "jobs",
        ".staging",
        ".worker.lock",
    ):
        if (directory / name).is_symlink():
            raise CorruptLibrary("Symlink in library storage")
    engine = sa.create_engine(
        sa.URL.create("sqlite", database=str(directory / "library.sqlite3")),
        connect_args={"timeout": 30},
        poolclass=NullPool,
    )
    event.listen(engine, "connect", _foreign_keys)
    return engine


def alembic_config(connection: Connection | None = None) -> Config:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    if connection is not None:
        config.attributes["connection"] = connection
    return config


def _legacy_object(obj, name, kind, reflected, compare_to):
    # SQLAlchemy cannot reflect the ON DELETE options from the old inline DDL.
    # Check those through SQLite's authoritative PRAGMA below instead.
    return kind != "foreign_key_constraint"


def adopt_legacy(connection: Connection, config: Config) -> None:
    context = MigrationContext.configure(connection)
    scripts = ScriptDirectory.from_config(config)
    heads = context.get_current_heads()
    if heads:
        if len(heads) != 1:
            raise CorruptLibrary("Unsupported library migration branches")
        try:
            scripts.get_revision(heads[0])
        except CommandError as exc:
            raise CorruptLibrary("Unsupported library database revision") from exc
        return
    version = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
    tables = set(sa.inspect(connection).get_table_names()) - {"alembic_version"}
    if version == 0 and not tables:
        return
    if version not in (1, 2):
        raise ValueError("Unsupported library database version")
    expected = legacy_schema() if version == 1 else legacy_versions_schema()
    for table in expected.tables.values():
        actual_keys = {
            (row[3], row[2], row[4], row[5], row[6])
            for row in connection.exec_driver_sql(
                f"PRAGMA foreign_key_list({table.name})"
            )
        }
        expected_keys = {
            (
                key.parent.name,
                key.column.table.name,
                key.column.name,
                key.onupdate or "NO ACTION",
                key.ondelete or "NO ACTION",
            )
            for key in table.foreign_keys
        }
        if actual_keys != expected_keys:
            raise CorruptLibrary(
                "Legacy database source references differ from its schema"
            )
    comparison = MigrationContext.configure(
        connection, opts={"include_object": _legacy_object}
    )
    if compare_metadata(comparison, expected):
        raise CorruptLibrary("Legacy database does not match its recorded schema")
    context.stamp(scripts, "0001_library" if version == 1 else "0002_song_versions")


@contextmanager
def migration_connection(engine: Engine):
    with engine.connect() as connection:
        # SQLite batch operations need FK enforcement disabled outside a
        # transaction; validate the entire result before committing and restore
        # normal enforcement on application connections via the connect hook.
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            yield connection
            if connection.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise CorruptLibrary("Migration would leave broken source references")
            connection.exec_driver_sql("PRAGMA user_version=0")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


def upgrade_database(engine: Engine) -> None:
    with migration_connection(engine) as connection:
        command.upgrade(alembic_config(connection), "head")


def check_database(engine: Engine) -> None:
    with migration_connection(engine) as connection:
        command.check(alembic_config(connection))
