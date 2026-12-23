import sqlalchemy as sa
from alembic import op

revision = "0005_song_deleted_at"
down_revision = "0004_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table(
        "songs", naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"}
    ) as batch:
        batch.add_column(sa.Column("deleted_at", sa.Text()))
        batch.drop_constraint("uq_songs_audio_sha256", type_="unique")
    op.create_index(
        "song_active_audio",
        "songs",
        ["audio_sha256"],
        unique=True,
        sqlite_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    raise RuntimeError("Restore a library backup to downgrade")
