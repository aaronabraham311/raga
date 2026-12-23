import sqlalchemy as sa
from alembic import op

revision = "0001_library"
down_revision = None
branch_labels = None
depends_on = None


def schema() -> sa.MetaData:
    # Frozen pre-Alembic schema, including SQLite's historical nullable TEXT PKs.
    metadata = sa.MetaData()
    sa.Table(
        "audio",
        metadata,
        sa.Column("sha256", sa.Text, primary_key=True, nullable=True),
        sa.Column("sample_rate", sa.Integer, nullable=False),
        sa.Column("frame_count", sa.Integer, nullable=False),
        sa.Column("byte_count", sa.Integer, nullable=False),
        sa.CheckConstraint("length(sha256) = 64"),
        sa.CheckConstraint("sample_rate > 0"),
        sa.CheckConstraint("frame_count > 0"),
        sa.CheckConstraint("byte_count > 0"),
    )
    sa.Table(
        "songs",
        metadata,
        sa.Column("id", sa.Text, primary_key=True, nullable=True),
        sa.Column(
            "audio_sha256",
            sa.Text,
            sa.ForeignKey("audio.sha256", ondelete="RESTRICT"),
            nullable=False,
            unique=True,
        ),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.CheckConstraint("length(id) = 32"),
        sa.CheckConstraint("length(trim(title)) BETWEEN 1 AND 200"),
    )
    table = sa.Table(
        "results",
        metadata,
        sa.Column("id", sa.Text, primary_key=True, nullable=True),
        sa.Column(
            "song_id",
            sa.Text,
            sa.ForeignKey("songs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.Column("bundle_sha256", sa.Text, nullable=False),
        sa.Column("configuration_id", sa.Text),
        sa.CheckConstraint("length(id) = 32"),
        sa.CheckConstraint("length(bundle_sha256) = 64"),
        sa.CheckConstraint("configuration_id IS NULL OR length(configuration_id) = 64"),
    )
    sa.Index("result_song", table.c.song_id, table.c.created_at, table.c.id)
    sa.Index("result_import", table.c.song_id, table.c.bundle_sha256)
    return metadata


def upgrade() -> None:
    schema().create_all(op.get_bind(), checkfirst=False)


def downgrade() -> None:
    raise RuntimeError("Automatic destructive library downgrades are not supported")
