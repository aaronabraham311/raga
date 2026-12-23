import sqlalchemy as sa
from alembic import op

revision = "0008_job_finished_at"
down_revision = "0007_job_duration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("finished_at", sa.Text(), nullable=True))


def downgrade() -> None:
    raise RuntimeError("Restore a library backup to downgrade")
