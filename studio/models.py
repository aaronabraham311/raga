from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class AudioRecord(Base):
    __tablename__ = "audio"
    __table_args__ = (
        CheckConstraint("length(sha256) = 64", name="ck_audio_sha256"),
        CheckConstraint("sample_rate > 0", name="ck_audio_sample_rate"),
        CheckConstraint("frame_count > 0", name="ck_audio_frame_count"),
        CheckConstraint("byte_count > 0", name="ck_audio_byte_count"),
    )

    sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    sample_rate: Mapped[int] = mapped_column(Integer)
    frame_count: Mapped[int] = mapped_column(Integer)
    byte_count: Mapped[int] = mapped_column(Integer)


class SongRecord(Base):
    __tablename__ = "songs"
    __table_args__ = (
        CheckConstraint("length(id) = 32", name="ck_songs_id"),
        CheckConstraint("length(trim(title)) BETWEEN 1 AND 200", name="ck_songs_title"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    audio_sha256: Mapped[str] = mapped_column(
        Text, ForeignKey("audio.sha256", ondelete="RESTRICT"), unique=True
    )
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)


class SongVersionRecord(Base):
    __tablename__ = "song_versions"
    __table_args__ = (
        CheckConstraint("length(id) = 32", name="ck_song_versions_id"),
        CheckConstraint("length(bundle_sha256) = 64", name="ck_song_versions_bundle"),
        CheckConstraint(
            "configuration_id IS NULL OR length(configuration_id) = 64",
            name="ck_song_versions_configuration",
        ),
        Index("song_version_song", "song_id", "created_at", "id"),
        Index("song_version_import", "song_id", "bundle_sha256"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    song_id: Mapped[str] = mapped_column(
        Text, ForeignKey("songs.id", ondelete="CASCADE")
    )
    created_at: Mapped[str] = mapped_column(Text)
    bundle_sha256: Mapped[str] = mapped_column(Text)
    configuration_id: Mapped[str | None] = mapped_column(Text)
