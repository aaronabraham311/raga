from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.sql.elements import quoted_name

from studio.migrations.versions.v001_library import schema as original_schema

revision = "0002_song_versions"
down_revision = "0001_library"
branch_labels = None
depends_on = None


def schema() -> sa.MetaData:
    metadata = sa.MetaData()
    for table in original_schema().sorted_tables:
        copy = table.to_metadata(
            metadata, name="song_versions" if table.name == "results" else table.name
        )
        if copy.name == "song_versions":
            for index in copy.indexes:
                assert index.name is not None
                index.name = quoted_name(
                    str(index.name).replace("result_", "song_version_"), None
                )
    return metadata


def upgrade() -> None:
    from studio.database import CorruptLibrary

    connection = op.get_bind()
    database = connection.engine.url.database
    if database is None:
        raise ValueError("Use a file-backed local library")
    root = Path(database).parent
    legacy, versions = root / "results", root / "song_versions"
    if legacy.is_symlink() or versions.is_symlink():
        raise CorruptLibrary("Symlink in library migration")
    if legacy.exists():
        if not legacy.is_dir() or versions.exists():
            raise CorruptLibrary("Ambiguous library bundle directories")
        legacy.rename(versions)
    elif not versions.is_dir():
        if connection.exec_driver_sql("SELECT 1 FROM results LIMIT 1").first():
            raise CorruptLibrary("Library bundle directory is missing")
        versions.mkdir(mode=0o700)
    op.rename_table("results", "song_versions")
    op.drop_index("result_song", table_name="song_versions")
    op.drop_index("result_import", table_name="song_versions")
    op.create_index(
        "song_version_song", "song_versions", ["song_id", "created_at", "id"]
    )
    op.create_index(
        "song_version_import", "song_versions", ["song_id", "bundle_sha256"]
    )


def downgrade() -> None:
    raise RuntimeError("Automatic filesystem/data downgrades are not supported")
