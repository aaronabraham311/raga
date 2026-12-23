from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    text,
)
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
        Index(
            "song_active_audio",
            "audio_sha256",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    audio_sha256: Mapped[str] = mapped_column(
        Text, ForeignKey("audio.sha256", ondelete="RESTRICT")
    )
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)
    deleted_at: Mapped[str | None] = mapped_column(Text)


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


class JobRecord(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("budget_usd > 0", name="ck_jobs_budget"),
        CheckConstraint("cost_usd IS NULL OR cost_usd >= 0", name="ck_jobs_cost"),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="ck_jobs_duration",
        ),
        Index("job_queue", "status", "created_at", "id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    request_id: Mapped[str] = mapped_column(Text, unique=True)
    song_id: Mapped[str] = mapped_column(
        Text, ForeignKey("songs.id", ondelete="CASCADE")
    )
    source_sha256: Mapped[str] = mapped_column(Text)
    submission_json: Mapped[str] = mapped_column(Text)
    configuration_json: Mapped[str] = mapped_column(Text)
    configuration_id: Mapped[str] = mapped_column(Text)
    budget_usd: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    song_version_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("song_versions.id", ondelete="SET NULL")
    )
    cost_usd: Mapped[float | None] = mapped_column(Float)
    billing_status: Mapped[str] = mapped_column(Text)
    cleanup_confirmed: Mapped[bool | None] = mapped_column(Boolean)
    message: Mapped[str | None] = mapped_column(Text)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
