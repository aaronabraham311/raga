import json
import os
import re
import shutil
import sqlite3
import tempfile
import wave
import zipfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from runner.arrangement.audio import MAX_UPLOAD_BYTES, prepare_audio
from runner.arrangement.performance import load_result
from runner.arrangement.schemas import AcceptedPerformance
from runner.arrangement.studio_tools import MAX_SCORE_BYTES

from .enums import ArtifactKind
from .files import confined_file, digest, read_regular
from .parsers import parse_provenance
from .schemas import (
    GenerationConfiguration,
    ImportReceipt,
    LibraryExport,
    Provenance,
    ResultDetail,
    ResultSummary,
    SongDetail,
    SongSummary,
)

_SCHEMA = """
CREATE TABLE audio (
    sha256 TEXT PRIMARY KEY CHECK(length(sha256) = 64),
    sample_rate INTEGER NOT NULL CHECK(sample_rate > 0),
    frame_count INTEGER NOT NULL CHECK(frame_count > 0),
    byte_count INTEGER NOT NULL CHECK(byte_count > 0)
);
CREATE TABLE songs (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    audio_sha256 TEXT NOT NULL UNIQUE REFERENCES audio(sha256) ON DELETE RESTRICT,
    title TEXT NOT NULL CHECK(length(trim(title)) BETWEEN 1 AND 200),
    created_at TEXT NOT NULL
);
CREATE TABLE results (
    id TEXT PRIMARY KEY CHECK(length(id) = 32),
    song_id TEXT NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    bundle_sha256 TEXT NOT NULL CHECK(length(bundle_sha256) = 64),
    configuration_id TEXT CHECK(configuration_id IS NULL OR length(configuration_id) = 64)
);
CREATE INDEX result_song ON results(song_id, created_at, id);
CREATE INDEX result_import ON results(song_id, bundle_sha256);
"""


class NotFound(Exception):
    pass


class CorruptLibrary(Exception):
    pass


def data_directory(value: Path | None = None) -> Path:
    path = (value or Path(os.environ.get("RAGA_DATA_DIR", "~/.raga"))).expanduser()
    path = path.resolve()
    # An ignored folder inside a checkout is still the wrong storage destination.
    if any((parent / ".git").exists() for parent in (path, *path.parents)):
        raise ValueError("RAGA_DATA_DIR must be outside a Git checkout")
    return path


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
    result = load_result(directory)
    if abs(result.metrics.duration - duration) > 1e-8:
        raise ValueError("Result duration differs from prepared recording")
    with wave.open(str(directory / "guitar.wav"), "rb") as audio:
        if (
            audio.getnchannels() != 1
            or audio.getsampwidth() != 2
            or audio.getframerate() != 22050
            or abs(audio.getnframes() - round(duration * 22050)) > 1
            or len(audio.readframes(audio.getnframes())) != audio.getnframes() * 2
        ):
            raise ValueError("Invalid or misaligned guitar WAV")
    return result


class Library:
    def __init__(self, directory: Path | None = None):
        self.root = data_directory(directory)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in ("audio", "results", ".staging"):
            path = self.root / name
            if path.is_symlink():
                raise ValueError("Symlink in library storage")
            path.mkdir(mode=0o700, exist_ok=True)
        if (self.root / "library.sqlite3").is_symlink():
            raise ValueError("Symlink library database")
        with self._connect() as connection:
            # SQLite's default rollback journal is sufficient for one local
            # writer. Avoid racing a journal-mode change during first startup.
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                # Schema creation is serialized and rechecked inside the lock.
                connection.execute("BEGIN IMMEDIATE")
                try:
                    if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
                        for statement in _SCHEMA.split(";"):
                            if statement.strip():
                                connection.execute(statement)
                        connection.execute("PRAGMA user_version=1")
                    connection.commit()
                except BaseException:
                    connection.rollback()
                    raise
            elif version != 1:
                raise ValueError("Unsupported library database version")

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(
            self.root / "library.sqlite3", timeout=30, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _write(self):
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.commit()
            except BaseException:
                connection.rollback()
                raise

    def import_result(
        self,
        audio: Path,
        bundle: Path,
        title: str,
        *,
        configuration: GenerationConfiguration | None = None,
        new_version: bool = False,
    ) -> ImportReceipt:
        title = title.strip()
        if not title or len(title) > 200:
            raise ValueError("Title must contain 1–200 characters")
        prepared = prepare_audio(read_regular(audio, MAX_UPLOAD_BYTES))
        metadata = prepared.metadata
        provenance = Provenance(
            source_sha256=prepared.source_sha256,
            prepared_sha256=metadata.sha256,
            configuration=configuration,
        )
        provenance_data = provenance.model_dump_json(indent=2).encode()
        if len(provenance_data) > 16384:
            raise ValueError("Result provenance must fit in 16 KiB")
        if bundle.is_symlink() or not bundle.is_dir():
            raise ValueError("Expected a regular accepted-result directory")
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
            with self._write() as connection:
                song = connection.execute(
                    "SELECT id FROM songs WHERE audio_sha256=?", (metadata.sha256,)
                ).fetchone()
                song_id = song["id"] if song else uuid4().hex
                prior = connection.execute(
                    "SELECT id FROM results WHERE song_id=? AND bundle_sha256=? "
                    "ORDER BY created_at, id LIMIT 1",
                    (song_id, identity),
                ).fetchone()
                if prior and not new_version:
                    # An idempotency hit never hides missing/corrupt stored data.
                    self.get_result(prior["id"])
                    return ImportReceipt(
                        song_id=song_id, result_id=prior["id"], reused=True
                    )
                source_path = self.root / "audio" / f"{metadata.sha256}.wav"
                if source_path.exists() or source_path.is_symlink():
                    checked = confined_file(
                        self.root, f"audio/{metadata.sha256}.wav", MAX_UPLOAD_BYTES
                    )
                    if (
                        digest(read_regular(checked, MAX_UPLOAD_BYTES))
                        != metadata.sha256
                    ):
                        raise CorruptLibrary("Stored recording checksum mismatch")
                else:
                    source.rename(source_path)
                connection.execute(
                    "INSERT OR IGNORE INTO audio VALUES (?, ?, ?, ?)",
                    (
                        metadata.sha256,
                        metadata.sample_rate,
                        metadata.frame_count,
                        len(prepared.wav),
                    ),
                )
                created_at = datetime.now(UTC).isoformat()
                if not song:
                    connection.execute(
                        "INSERT INTO songs VALUES (?, ?, ?, ?)",
                        (song_id, metadata.sha256, title, created_at),
                    )
                result_id = uuid4().hex
                published = self.root / "results" / result_id
                try:
                    candidate.rename(published)
                    connection.execute(
                        "INSERT INTO results VALUES (?, ?, ?, ?, ?)",
                        (
                            result_id,
                            song_id,
                            created_at,
                            identity,
                            _configuration_id(configuration),
                        ),
                    )
                except BaseException:
                    if published.exists():
                        shutil.rmtree(published)
                    raise
            return ImportReceipt(song_id=song_id, result_id=result_id, reused=False)

    def list_songs(self, *, limit: int = 100, offset: int = 0) -> list[SongSummary]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid pagination")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT s.id, s.title, s.created_at, a.sample_rate, a.frame_count, "
                "(SELECT count(*) FROM results r WHERE r.song_id=s.id) result_count "
                "FROM songs s JOIN audio a ON s.audio_sha256=a.sha256 "
                "ORDER BY s.created_at, s.id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [
            SongSummary(
                **dict(row), duration_seconds=row["frame_count"] / row["sample_rate"]
            )
            for row in rows
        ]

    def get_song(self, song_id: str) -> SongDetail:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT s.id, s.title, s.created_at, a.sample_rate, a.frame_count "
                "FROM songs s JOIN audio a ON s.audio_sha256=a.sha256 WHERE s.id=?",
                (_id(song_id),),
            ).fetchone()
            if not row:
                raise NotFound("Unknown song")
            results = connection.execute(
                "SELECT id, song_id, created_at, configuration_id FROM results "
                "WHERE song_id=? ORDER BY created_at, id",
                (song_id,),
            ).fetchall()
        return SongDetail(
            **dict(row),
            duration_seconds=row["frame_count"] / row["sample_rate"],
            result_count=len(results),
            results=[ResultSummary(**dict(result)) for result in results],
        )

    def _result_row(self, result_id: str):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT r.*, s.audio_sha256, a.sample_rate, a.frame_count "
                "FROM results r JOIN songs s ON r.song_id=s.id "
                "JOIN audio a ON s.audio_sha256=a.sha256 WHERE r.id=?",
                (_id(result_id),),
            ).fetchone()
        if row is None:
            raise NotFound("Unknown result")
        return row

    def get_result(self, result_id: str) -> ResultDetail:
        row = self._result_row(result_id)
        try:
            for name, limit in (
                ("part.json", MAX_SCORE_BYTES),
                ("guitar.wav", MAX_UPLOAD_BYTES),
                ("provenance.json", 16384),
            ):
                confined_file(self.root, f"results/{result_id}/{name}", limit)
            directory = self.root / "results" / result_id
            if _bundle_digest(directory) != row["bundle_sha256"]:
                raise ValueError("Bundle checksum mismatch")
            performance = _validate_bundle(
                directory, row["frame_count"] / row["sample_rate"]
            )
            provenance = parse_provenance((directory / "provenance.json").read_bytes())
            if (
                provenance.prepared_sha256 != row["audio_sha256"]
                or _configuration_id(provenance.configuration)
                != row["configuration_id"]
            ):
                raise ValueError("Provenance differs from library index")
        except (OSError, ValueError, EOFError, wave.Error) as exc:
            raise CorruptLibrary("Result bundle is missing or corrupt") from exc
        return ResultDetail(
            id=result_id,
            song_id=row["song_id"],
            created_at=row["created_at"],
            configuration_id=row["configuration_id"],
            performance=performance,
            provenance=provenance,
            artifacts={
                kind: f"/api/v1/results/{result_id}/artifacts/{kind}"
                for kind in ArtifactKind
            },
        )

    def artifact(self, result_id: str, kind: ArtifactKind) -> Path:
        result = self.get_result(result_id)
        if kind != ArtifactKind.SOURCE:
            name = {
                ArtifactKind.PART: "part.json",
                ArtifactKind.GUITAR: "guitar.wav",
                ArtifactKind.PROVENANCE: "provenance.json",
            }[kind]
            return self.root / "results" / result_id / name
        try:
            sha256 = result.provenance.prepared_sha256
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
            if not song.results:
                raise ValueError("Song has no accepted results")
            with destination.open("xb") as output:
                try:
                    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                        archive.writestr(
                            "library.json", LibraryExport(song=song).model_dump_json()
                        )
                        first = song.results[0].id
                        archive.write(
                            self.artifact(first, ArtifactKind.SOURCE), "source.wav"
                        )
                        for result in song.results:
                            for kind in (
                                ArtifactKind.PART,
                                ArtifactKind.GUITAR,
                                ArtifactKind.PROVENANCE,
                            ):
                                path = self.artifact(result.id, kind)
                                archive.write(path, f"results/{result.id}/{path.name}")
                except BaseException:
                    destination.unlink()
                    raise

    def delete_song(self, song_id: str) -> None:
        # This first slice has no jobs/worker. Generation must add active-job
        # restrictions before exposing deletion through HTTP.
        if any((self.root / name).is_symlink() for name in ("audio", "results")):
            raise CorruptLibrary("Symlink in library storage")
        with self._write() as connection:
            row = connection.execute(
                "SELECT audio_sha256 FROM songs WHERE id=?", (_id(song_id),)
            ).fetchone()
            if row is None:
                raise NotFound("Unknown song")
            if not re.fullmatch(r"[0-9a-f]{64}", row["audio_sha256"]):
                raise CorruptLibrary("Invalid recording identity")
            result_ids = [
                result[0]
                for result in connection.execute(
                    "SELECT id FROM results WHERE song_id=?", (song_id,)
                )
            ]
            connection.execute("DELETE FROM songs WHERE id=?", (song_id,))
        # Remove only unindexed files after the metadata commit. A crash leaves
        # unreachable files rather than published rows pointing at deleted data.
        for result_id in result_ids:
            directory = self.root / "results" / _id(result_id)
            if directory.is_symlink():
                directory.unlink()
            elif directory.exists():
                shutil.rmtree(directory)
        with self._write() as connection:
            sha256 = row["audio_sha256"]
            if not connection.execute(
                "SELECT 1 FROM songs WHERE audio_sha256=?", (sha256,)
            ).fetchone():
                (self.root / "audio" / f"{sha256}.wav").unlink(missing_ok=True)
                connection.execute("DELETE FROM audio WHERE sha256=?", (sha256,))
