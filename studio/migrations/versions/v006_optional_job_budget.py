import sqlalchemy as sa
from alembic import op

revision = "0006_optional_job_budget"
down_revision = "0005_song_deleted_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.alter_column("budget_usd", existing_type=sa.Float(), nullable=True)


def downgrade() -> None:
    raise RuntimeError("Restore a library backup to downgrade")
