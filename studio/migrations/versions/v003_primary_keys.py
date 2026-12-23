import sqlalchemy as sa
from alembic import op

from studio.migrations.versions.v002_song_versions import schema as previous_schema

revision = "0003_primary_keys"
down_revision = "0002_song_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLite TEXT PRIMARY KEY alone historically permitted NULL. Preserve all
    # existing constraints explicitly during Alembic's SQLite copy-and-move.
    previous = previous_schema()
    for table in previous.tables.values():
        for constraint in tuple(table.constraints):
            if isinstance(constraint, sa.CheckConstraint):
                table.constraints.remove(constraint)
    with op.batch_alter_table(
        "audio",
        copy_from=previous.tables["audio"],
        table_args=(
            sa.CheckConstraint("length(sha256) = 64", name="ck_audio_sha256"),
            sa.CheckConstraint("sample_rate > 0", name="ck_audio_sample_rate"),
            sa.CheckConstraint("frame_count > 0", name="ck_audio_frame_count"),
            sa.CheckConstraint("byte_count > 0", name="ck_audio_byte_count"),
        ),
    ) as batch:
        batch.alter_column("sha256", existing_type=sa.Text(), nullable=False)
    with op.batch_alter_table(
        "songs",
        copy_from=previous.tables["songs"],
        table_args=(
            sa.CheckConstraint("length(id) = 32", name="ck_songs_id"),
            sa.CheckConstraint(
                "length(trim(title)) BETWEEN 1 AND 200", name="ck_songs_title"
            ),
        ),
    ) as batch:
        batch.alter_column("id", existing_type=sa.Text(), nullable=False)
    with op.batch_alter_table(
        "song_versions",
        copy_from=previous.tables["song_versions"],
        table_args=(
            sa.CheckConstraint("length(id) = 32", name="ck_song_versions_id"),
            sa.CheckConstraint(
                "length(bundle_sha256) = 64", name="ck_song_versions_bundle"
            ),
            sa.CheckConstraint(
                "configuration_id IS NULL OR length(configuration_id) = 64",
                name="ck_song_versions_configuration",
            ),
        ),
    ) as batch:
        batch.alter_column("id", existing_type=sa.Text(), nullable=False)


def downgrade() -> None:
    raise RuntimeError("Automatic constraint-weakening downgrades are not supported")
