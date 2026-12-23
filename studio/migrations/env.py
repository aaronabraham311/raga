from alembic import context

from studio.database import (
    adopt_legacy,
    data_directory,
    database_engine,
    migration_connection,
)
from studio.models import Base


def run(connection):
    adopt_legacy(connection, context.config)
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
    raise RuntimeError("Use an online local SQLite library for migrations")
else:
    engine = database_engine(data_directory())
    try:
        with migration_connection(engine) as connection:
            run(connection)
    finally:
        engine.dispose()
