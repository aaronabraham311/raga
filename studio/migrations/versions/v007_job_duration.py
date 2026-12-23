import sqlalchemy as sa
from alembic import op

revision = "0007_job_duration"
down_revision = "0006_optional_job_budget"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column(
            "duration_seconds",
            sa.Float(),
            nullable=False,
            server_default=sa.text("180"),
        ),
    )
    with op.batch_alter_table("jobs") as batch:
        batch.alter_column(
            "duration_seconds", existing_type=sa.Float(), server_default=None
        )
        batch.create_check_constraint("ck_jobs_duration", "duration_seconds >= 0")


def downgrade() -> None:
    raise RuntimeError("Restore a library backup to downgrade")
