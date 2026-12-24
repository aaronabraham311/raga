from alembic import context

from evals.analysis.models import Base

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("Use the analysis CLI to migrate the local index")
context.configure(connection=connection, target_metadata=Base.metadata)
with context.begin_transaction():
    context.run_migrations()
