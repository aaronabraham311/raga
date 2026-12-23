import sqlalchemy as sa
from alembic import op

revision = "0005_song_deletions"
down_revision = "0004_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "song_deletions",
        sa.Column("song_id", sa.Text(), primary_key=True, nullable=False),
        sa.Column("artifacts_json", sa.Text(), nullable=False),
        sa.CheckConstraint("length(song_id) = 32", name="ck_song_deletions_id"),
    )


def downgrade() -> None:
    raise RuntimeError("Restore a library backup to downgrade")
