import sqlalchemy as sa
from alembic import op

revision = "0002_billing"
down_revision = "0001_analysis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("calls", sa.Column("verified_charge_json", sa.Text(), nullable=True))
    op.create_table(
        "queues",
        sa.Column("queue_sha256", sa.Text(), primary_key=True, nullable=False),
        sa.Column("archive_prefix", sa.Text(), nullable=True),
        sa.Column("queue_json", sa.Text(), nullable=True),
        sa.Column("policy_json", sa.Text(), nullable=True),
        sa.Column("state_json", sa.Text(), nullable=True),
        sa.Column("report_json", sa.Text(), nullable=True),
    )
    op.create_table(
        "baseline_receipts",
        sa.Column("path", sa.Text(), primary_key=True, nullable=False),
        sa.Column(
            "trial_id", sa.Text(), sa.ForeignKey("trials.trial_id"), nullable=True
        ),
        sa.Column("receipt_json", sa.Text(), nullable=True),
        sa.Column("native_sha256", sa.Text(), nullable=True),
        sa.Column("native_archive_path", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("baseline_receipts")
    op.drop_table("queues")
    op.drop_column("calls", "verified_charge_json")
