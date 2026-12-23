import os
from pathlib import Path

from alembic import context

from evals.archive.database import database_engine
from evals.archive.models import Base


def run(connection):
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,
        compare_type=True,
        transactional_ddl=True,
    )
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    run(connection)
elif context.is_offline_mode():
    raise RuntimeError("Use an online local SQLite analysis database for migrations")
else:
    database = os.environ.get("RAGA_ARCHIVE_DATABASE")
    if not database:
        raise ValueError("RAGA_ARCHIVE_DATABASE must name the analysis database")
    engine = database_engine(Path(database))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            run(connection)
            if connection.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise ValueError("analysis migration leaves broken references")
    finally:
        engine.dispose()
