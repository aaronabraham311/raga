import sqlalchemy as sa
from alembic import op

revision = "0004_jobs"
down_revision = "0003_primary_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("request_id", sa.Text(), nullable=False, unique=True),
        sa.Column(
            "song_id",
            sa.Text(),
            sa.ForeignKey("songs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_sha256", sa.Text(), nullable=False),
        sa.Column("submission_json", sa.Text(), nullable=False),
        sa.Column("configuration_json", sa.Text(), nullable=False),
        sa.Column("configuration_id", sa.Text(), nullable=False),
        sa.Column("budget_usd", sa.Float(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column(
            "song_version_id",
            sa.Text(),
            sa.ForeignKey("song_versions.id", ondelete="SET NULL"),
        ),
        sa.Column("cost_usd", sa.Float()),
        sa.Column("billing_status", sa.Text(), nullable=False),
        sa.Column("cleanup_confirmed", sa.Boolean()),
        sa.Column("message", sa.Text()),
        sa.CheckConstraint("budget_usd > 0", name="ck_jobs_budget"),
        sa.CheckConstraint("cost_usd IS NULL OR cost_usd >= 0", name="ck_jobs_cost"),
    )
    op.create_index("job_queue", "jobs", ["status", "created_at", "id"])


def downgrade() -> None:
    raise RuntimeError("Restore a library backup to downgrade")
