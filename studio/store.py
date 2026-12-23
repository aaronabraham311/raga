import json
import logging
import re
import shutil
import stat
import tempfile
import wave
import zipfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from runner.arrangement.audio import MAX_UPLOAD_BYTES, prepare_audio
from runner.arrangement.performance import load_result
from runner.arrangement.schemas import AcceptedPerformance, PreparedAudio
from runner.arrangement.studio_tools import MAX_SCORE_BYTES

from .database import CorruptLibrary, data_directory, database_engine, upgrade_database
from .enums import (
    ArtifactKind,
    BillingStatus,
    JobStatus,
    SongVersionOrigin,
    SourceAssociation,
)
from .files import confined_file, digest, read_regular
from .models import (
    AudioRecord,
    JobRecord,
    SongRecord,
    SongVersionRecord,
)
from .parsers import parse_song_version_provenance
from .schemas import (
    GenerationConfiguration,
    LibraryExport,
    SongDetail,
    SongSummary,
    SongVersion,
    SongVersionImportReceipt,
    SongVersionProvenance,
    SongVersionSummary,
)


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def _id(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        raise NotFound("Unknown library ID")
    return value


def _configuration_id(configuration: GenerationConfiguration | None) -> str | None:
    if configuration is None:
        return None
    return digest(
        json.dumps(
            configuration.model_dump(), sort_keys=True, separators=(",", ":")
        ).encode()
    )


def _bundle_digest(directory: Path) -> str:
    # A canonical mapping binds each member name to its exact content identity.
    identities = {
        name: digest(read_regular(directory / name, limit))
        for name, limit in (
            ("part.json", MAX_SCORE_BYTES),
            ("guitar.wav", MAX_UPLOAD_BYTES),
            ("provenance.json", 16384),
        )
    }
    return digest(json.dumps(identities, sort_keys=True).encode())


def _validate_bundle(directory: Path, duration: float) -> AcceptedPerformance:
    # Call the RAG-30 reader, then also check that its WAV really is playable and
    # aligned with the paired source (the contract itself verifies its checksum).
    performance = load_result(directory)
    if abs(performance.metrics.duration - duration) > 1e-8:
        raise ValueError("Song version duration differs from prepared recording")
    with wave.open(str(directory / "guitar.wav"), "rb") as audio:
        if (
            audio.getnchannels() != 1
            or audio.getsampwidth() != 2
            or audio.getframerate() != 22050
            or abs(audio.getnframes() - round(duration * 22050)) > 1
            or len(audio.readframes(audio.getnframes())) != audio.getnframes() * 2
        ):
            raise ValueError("Invalid or misaligned guitar WAV")
    return performance


class Library:
    def __init__(self, directory: Path | None = None):
        self.root = data_directory(directory)
        self.engine = database_engine(self.root)
        try:
            upgrade_database(self.engine)
            for name in ("audio", "song_versions", ".staging"):
                (self.root / name).mkdir(mode=0o700, exist_ok=True)
            self._resume_deletions()
        except BaseException:
            self.engine.dispose()
            raise

    def close(self) -> None:
        self.engine.dispose()

    @contextmanager
    def _write(self):
        with Session(self.engine, expire_on_commit=False) as session:
            # SQLite's explicit writer claim still protects publication and
            # deduplication across independent local processes.
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            try:
                yield session
                session.commit()
            except BaseException:
                session.rollback()
                raise

    def _save_recording(
        self,
        session: Session,
        prepared: PreparedAudio,
        source: Path,
        song_id: str,
        title: str,
    ) -> None:
        metadata = prepared.metadata
        source_path = self.root / "audio" / f"{metadata.sha256}.wav"
        if source_path.exists() or source_path.is_symlink():
            checked = confined_file(
                self.root, f"audio/{metadata.sha256}.wav", MAX_UPLOAD_BYTES
            )
            if digest(read_regular(checked, MAX_UPLOAD_BYTES)) != metadata.sha256:
                raise CorruptLibrary("Stored recording checksum mismatch")
        else:
            source.rename(source_path)
        if session.get(AudioRecord, metadata.sha256) is None:
            session.add(
                AudioRecord(
                    sha256=metadata.sha256,
                    sample_rate=metadata.sample_rate,
                    frame_count=metadata.frame_count,
                    byte_count=len(prepared.wav),
                )
            )
            session.flush()
        created_at = datetime.now(UTC).isoformat()
        if session.get(SongRecord, song_id) is None:
            session.add(
                SongRecord(
                    id=song_id,
                    audio_sha256=metadata.sha256,
                    title=title,
                    created_at=created_at,
                )
            )
            session.flush()

    def import_audio(self, audio: Path, title: str) -> SongDetail:
        title = title.strip()
        if not title or len(title) > 200:
            raise ValueError("Title must contain 1–200 characters")
        prepared = prepare_audio(read_regular(audio, MAX_UPLOAD_BYTES))
        with tempfile.TemporaryDirectory(dir=self.root / ".staging") as temporary:
            source = Path(temporary) / "source.wav"
            source.write_bytes(prepared.wav)
            with self._write() as session:
                song_id = (
                    session.scalar(
                        select(SongRecord.id).where(
                            SongRecord.audio_sha256 == prepared.metadata.sha256,
                            SongRecord.deleted_at.is_(None),
                        )
                    )
                    or uuid4().hex
                )
                self._save_recording(session, prepared, source, song_id, title)
        return self.get_song(song_id)

    def import_song_version(
        self,
        audio: Path,
        bundle: Path,
        title: str,
        *,
        configuration: GenerationConfiguration | None = None,
        new_version: bool = False,
        _job_id: str | None = None,
    ) -> SongVersionImportReceipt:
        title = title.strip()
        if not title or len(title) > 200:
            raise ValueError("Title must contain 1–200 characters")
        prepared = prepare_audio(read_regular(audio, MAX_UPLOAD_BYTES))
        metadata = prepared.metadata
        provenance = SongVersionProvenance(
            source_sha256=prepared.source_sha256,
            prepared_sha256=metadata.sha256,
            configuration=configuration,
            origin=SongVersionOrigin.GENERATED
            if _job_id
            else SongVersionOrigin.SAVED_IMPORT,
            source_association=SourceAssociation.PREPARED_RECORDING
            if _job_id
            else SourceAssociation.OPERATOR_PAIRED,
        )
        provenance_data = provenance.model_dump_json(indent=2).encode()
        if len(provenance_data) > 16384:
            raise ValueError("Song version provenance must fit in 16 KiB")
        if bundle.is_symlink() or not bundle.is_dir():
            raise ValueError("Expected a regular accepted-song-version directory")
        # Copy allowlisted files to private staging before checking or publishing.
        # No journal, session, source filename or legacy conversion is inferred.
        with tempfile.TemporaryDirectory(dir=self.root / ".staging") as temporary:
            candidate = Path(temporary) / "bundle"
            candidate.mkdir()
            for name, limit in (
                ("part.json", MAX_SCORE_BYTES),
                ("guitar.wav", MAX_UPLOAD_BYTES),
            ):
                (candidate / name).write_bytes(read_regular(bundle / name, limit))
            _validate_bundle(candidate, metadata.duration_seconds)
            (candidate / "provenance.json").write_bytes(provenance_data)
            identity = _bundle_digest(candidate)
            source = Path(temporary) / "source.wav"
            source.write_bytes(prepared.wav)
            with self._write() as session:
                job = session.get(JobRecord, _job_id) if _job_id else None
                if _job_id and (
                    job is None
                    or job.status != JobStatus.RUNNING
                    or job.cancel_requested
                    or job.source_sha256 != metadata.sha256
                    or job.configuration_id != _configuration_id(configuration)
                ):
                    raise Conflict("Job cannot publish a result")
                song = session.scalar(
                    select(SongRecord).where(
                        SongRecord.audio_sha256 == metadata.sha256,
                        SongRecord.deleted_at.is_(None),
                    )
                )
                if job is not None and (song is None or job.song_id != song.id):
                    raise Conflict("Job cannot publish a result")
                song_id = song.id if song else uuid4().hex
                prior = session.scalar(
                    select(SongVersionRecord)
                    .where(
                        SongVersionRecord.song_id == song_id,
                        SongVersionRecord.bundle_sha256 == identity,
                    )
                    .order_by(SongVersionRecord.created_at, SongVersionRecord.id)
                    .limit(1)
                )
                if prior is not None and not new_version:
                    self.get_song_version(prior.id)
                    return SongVersionImportReceipt(
                        song_id=song_id, song_version_id=prior.id, reused=True
                    )
                self._save_recording(session, prepared, source, song_id, title)
                created_at = datetime.now(UTC).isoformat()
                song_version_id = _job_id or uuid4().hex
                published = self.root / "song_versions" / song_version_id
                existed = published.exists() or published.is_symlink()
                if existed and (
                    published.is_symlink() or _bundle_digest(published) != identity
                ):
                    raise CorruptLibrary("Conflicting published job bundle")
                try:
                    if not existed:
                        candidate.rename(published)
                    session.add(
                        SongVersionRecord(
                            id=song_version_id,
                            song_id=song_id,
                            created_at=created_at,
                            bundle_sha256=identity,
                            configuration_id=_configuration_id(configuration),
                        )
                    )
                    session.flush()
                    if job is not None:
                        job.song_version_id = song_version_id
                        job.finished_at = datetime.now(UTC).isoformat()
                        job.status = JobStatus.COMPLETED
                except BaseException:
                    if not existed and published.exists():
                        shutil.rmtree(published)
                    raise
            return SongVersionImportReceipt(
                song_id=song_id, song_version_id=song_version_id, reused=False
            )

    def list_songs(self, *, limit: int = 100, offset: int = 0) -> list[SongSummary]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid pagination")
        version_count = (
            select(func.count())
            .where(SongVersionRecord.song_id == SongRecord.id)
            .scalar_subquery()
        )
        with Session(self.engine) as session:
            rows = session.execute(
                select(SongRecord, AudioRecord, version_count)
                .join(AudioRecord, SongRecord.audio_sha256 == AudioRecord.sha256)
                .where(SongRecord.deleted_at.is_(None))
                .order_by(SongRecord.created_at, SongRecord.id)
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                SongSummary(
                    id=song.id,
                    title=song.title,
                    created_at=song.created_at,
                    duration_seconds=audio.frame_count / audio.sample_rate,
                    sample_rate=audio.sample_rate,
                    frame_count=audio.frame_count,
                    version_count=count,
                )
                for song, audio, count in rows
            ]

    def get_song(self, song_id: str) -> SongDetail:
        with Session(self.engine) as session:
            row = session.execute(
                select(SongRecord, AudioRecord)
                .join(AudioRecord, SongRecord.audio_sha256 == AudioRecord.sha256)
                .where(SongRecord.id == _id(song_id), SongRecord.deleted_at.is_(None))
            ).first()
            if row is None:
                raise NotFound("Unknown song")
            song, audio = row
            versions = session.scalars(
                select(SongVersionRecord)
                .where(SongVersionRecord.song_id == song_id)
                .order_by(SongVersionRecord.created_at, SongVersionRecord.id)
            ).all()
            return SongDetail(
                id=song.id,
                title=song.title,
                created_at=song.created_at,
                duration_seconds=audio.frame_count / audio.sample_rate,
                sample_rate=audio.sample_rate,
                frame_count=audio.frame_count,
                version_count=len(versions),
                versions=[
                    SongVersionSummary(
                        id=version.id,
                        song_id=version.song_id,
                        created_at=version.created_at,
                        configuration_id=version.configuration_id,
                    )
                    for version in versions
                ],
            )

    def _song_version_record(
        self, song_version_id: str
    ) -> tuple[SongVersionRecord, AudioRecord]:
        with Session(self.engine) as session:
            row = session.execute(
                select(SongVersionRecord, AudioRecord)
                .join(SongRecord, SongVersionRecord.song_id == SongRecord.id)
                .join(AudioRecord, SongRecord.audio_sha256 == AudioRecord.sha256)
                .where(
                    SongVersionRecord.id == _id(song_version_id),
                    SongRecord.deleted_at.is_(None),
                )
            ).first()
            if row is None:
                raise NotFound("Unknown song version")
            version, audio = row
            return version, audio

    def get_song_version(self, song_version_id: str) -> SongVersion:
        version, audio = self._song_version_record(song_version_id)
        try:
            for name, limit in (
                ("part.json", MAX_SCORE_BYTES),
                ("guitar.wav", MAX_UPLOAD_BYTES),
                ("provenance.json", 16384),
            ):
                confined_file(
                    self.root, f"song_versions/{song_version_id}/{name}", limit
                )
            directory = self.root / "song_versions" / song_version_id
            if _bundle_digest(directory) != version.bundle_sha256:
                raise ValueError("Bundle checksum mismatch")
            performance = _validate_bundle(
                directory, audio.frame_count / audio.sample_rate
            )
            provenance = parse_song_version_provenance(
                (directory / "provenance.json").read_bytes()
            )
            if (
                provenance.prepared_sha256 != audio.sha256
                or _configuration_id(provenance.configuration)
                != version.configuration_id
            ):
                raise ValueError("Song version provenance differs from library index")
        except (OSError, ValueError, EOFError, wave.Error) as exc:
            raise CorruptLibrary("Song version bundle is missing or corrupt") from exc
        return SongVersion(
            id=song_version_id,
            song_id=version.song_id,
            created_at=version.created_at,
            configuration_id=version.configuration_id,
            performance=performance,
            provenance=provenance,
            artifacts={
                kind: f"/api/v1/song-versions/{song_version_id}/artifacts/{kind}"
                for kind in ArtifactKind
            },
        )

    def song_version_artifact(self, song_version_id: str, kind: ArtifactKind) -> Path:
        version = self.get_song_version(song_version_id)
        if kind != ArtifactKind.SOURCE:
            name = {
                ArtifactKind.PART: "part.json",
                ArtifactKind.GUITAR: "guitar.wav",
                ArtifactKind.PROVENANCE: "provenance.json",
            }[kind]
            return self.root / "song_versions" / song_version_id / name
        try:
            sha256 = version.provenance.prepared_sha256
            path = confined_file(self.root, f"audio/{sha256}.wav", MAX_UPLOAD_BYTES)
            if digest(read_regular(path, MAX_UPLOAD_BYTES)) != sha256:
                raise ValueError("Source checksum mismatch")
            return path
        except (OSError, ValueError) as exc:
            raise CorruptLibrary("Prepared recording is missing or corrupt") from exc

    def export_song(self, song_id: str, destination: Path) -> None:
        # Hold the writer lock so a concurrent CLI delete cannot remove members.
        # Export includes only the same allowlist as the API, never the database.
        with self._write():
            song = self.get_song(song_id)
            if not song.versions:
                raise ValueError("Song has no accepted versions")
            with destination.open("xb") as output:
                try:
                    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                        archive.writestr(
                            "library.json", LibraryExport(song=song).model_dump_json()
                        )
                        first = song.versions[0].id
                        archive.write(
                            self.song_version_artifact(first, ArtifactKind.SOURCE),
                            "source.wav",
                        )
                        for version in song.versions:
                            for kind in (
                                ArtifactKind.PART,
                                ArtifactKind.GUITAR,
                                ArtifactKind.PROVENANCE,
                            ):
                                path = self.song_version_artifact(version.id, kind)
                                archive.write(
                                    path, f"song_versions/{version.id}/{path.name}"
                                )
                except BaseException:
                    destination.unlink()
                    raise

    def delete_song(self, song_id: str) -> None:
        song_id = _id(song_id)
        self._check_deletion_storage()
        with self._write() as session:
            song = session.get(SongRecord, song_id)
            if song is not None and song.deleted_at is None:
                jobs = session.scalars(
                    select(JobRecord).where(JobRecord.song_id == song_id)
                ).all()
                if any(
                    job.status in (JobStatus.QUEUED, JobStatus.RUNNING) for job in jobs
                ):
                    raise Conflict(
                        "Cancel active jobs and wait for them to stop before deletion"
                    )
                if any(job.billing_status == BillingStatus.UNKNOWN for job in jobs):
                    raise Conflict("Resolve unknown job billing before deletion")
                if any(job.cleanup_confirmed is False for job in jobs):
                    raise Conflict("Confirm remote sandbox cleanup before deletion")
                song.deleted_at = datetime.now(UTC).isoformat()
        self._finish_deletion(song_id)

    def _check_deletion_storage(self) -> None:
        if any(
            (self.root / name).is_symlink()
            for name in ("audio", "song_versions", "jobs")
        ):
            raise CorruptLibrary("Symlink in library storage")

    def _finish_deletion(self, song_id: str) -> None:
        self._check_deletion_storage()
        with self._write() as session:
            song = session.get(SongRecord, song_id)
            if song is None or song.deleted_at is None:
                return
            for folder, ids in (
                (
                    "song_versions",
                    session.scalars(
                        select(SongVersionRecord.id).where(
                            SongVersionRecord.song_id == song_id
                        )
                    ).all(),
                ),
                (
                    "jobs",
                    session.scalars(
                        select(JobRecord.id).where(JobRecord.song_id == song_id)
                    ).all(),
                ),
            ):
                for identifier in ids:
                    directory = self.root / folder / _id(identifier)
                    try:
                        mode = directory.lstat().st_mode
                    except FileNotFoundError:
                        continue
                    if stat.S_ISDIR(mode):
                        shutil.rmtree(directory)
                    else:
                        directory.unlink()
            unreferenced = (
                session.scalar(
                    select(SongRecord.id).where(
                        SongRecord.audio_sha256 == song.audio_sha256,
                        SongRecord.id != song_id,
                    )
                )
                is None
            )
            if unreferenced:
                (self.root / "audio" / f"{song.audio_sha256}.wav").unlink(
                    missing_ok=True
                )
            session.execute(delete(SongRecord).where(SongRecord.id == song_id))
            if unreferenced:
                session.execute(
                    delete(AudioRecord).where(AudioRecord.sha256 == song.audio_sha256)
                )

    def _resume_deletions(self) -> None:
        with Session(self.engine) as session:
            ids = list(
                session.scalars(
                    select(SongRecord.id).where(SongRecord.deleted_at.is_not(None))
                )
            )
        for song_id in ids:
            try:
                self._finish_deletion(song_id)
            except OSError:
                logging.getLogger(__name__).warning(
                    "Song file cleanup is pending; retry deletion or restart after resolving disk access"
                )

    def source_audio(self, song_id: str) -> Path:
        with Session(self.engine) as session:
            song = session.get(SongRecord, _id(song_id))
            if song is None or song.deleted_at is not None:
                raise NotFound("Unknown song")
            sha256 = song.audio_sha256
        try:
            path = confined_file(self.root, f"audio/{sha256}.wav", MAX_UPLOAD_BYTES)
            if digest(read_regular(path, MAX_UPLOAD_BYTES)) != sha256:
                raise ValueError("Source checksum mismatch")
            return path
        except (OSError, ValueError) as exc:
            raise CorruptLibrary("Prepared recording is missing or corrupt") from exc
