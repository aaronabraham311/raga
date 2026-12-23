import math
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from .enums import BillingStatus, JobStatus, LedgerState
from .files import read_regular
from .models import JobRecord, SongRecord, SongVersionRecord
from .parsers import (
    parse_attempt_summary,
    parse_configuration,
    parse_job_ledger,
    parse_job_request,
    parse_progress_log,
)
from .schemas import GenerationConfiguration, Job, JobRequest, JobSummary, StoredJob
from .store import Conflict, CorruptLibrary, Library, NotFound, _configuration_id, _id

ACTIVE = (JobStatus.QUEUED, JobStatus.RUNNING)


def _stored(row: JobRecord) -> StoredJob:
    return StoredJob(
        created_at=row.created_at,
        finished_at=row.finished_at,
        id=row.id,
        song_id=row.song_id,
        status=JobStatus(row.status),
        song_version_id=row.song_version_id,
        cost_usd=row.cost_usd,
        duration_seconds=row.duration_seconds,
        billing_status=BillingStatus(row.billing_status),
        cancel_requested=row.cancel_requested,
        cleanup_confirmed=row.cleanup_confirmed,
        message=row.message,
        submission=parse_job_request(row.submission_json),
        configuration=parse_configuration(row.configuration_json.encode()),
        source_sha256=row.source_sha256,
    )


def public_job(job: StoredJob) -> Job:
    return Job.model_validate(job.model_dump(include=set(Job.model_fields)))


class Jobs:
    def __init__(self, library: Library):
        self.library = library
        (library.root / "jobs").mkdir(mode=0o700, exist_ok=True)

    def directory(self, job_id: str) -> Path:
        return self.library.root / "jobs" / _id(job_id)

    def get(self, job_id: str) -> StoredJob:
        with Session(self.library.engine) as session:
            row = session.scalar(
                select(JobRecord)
                .join(SongRecord, JobRecord.song_id == SongRecord.id)
                .where(JobRecord.id == _id(job_id), SongRecord.deleted_at.is_(None))
            )
            if row is None:
                raise NotFound("Unknown job")
            return self._with_progress(_stored(row))

    def _with_progress(self, job: StoredJob) -> StoredJob:
        path = self.directory(job.id) / "progress.json"
        try:
            if path.exists():
                job.narration.extend(
                    parse_progress_log(read_regular(path, 131072)).messages
                )
        except OSError, ValueError:
            pass
        return job

    def list_jobs(self, *, limit: int = 100, offset: int = 0) -> list[JobSummary]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid pagination")
        with Session(self.library.engine) as session:
            rows = session.execute(
                select(JobRecord, SongRecord.title)
                .join(SongRecord, JobRecord.song_id == SongRecord.id)
                .where(SongRecord.deleted_at.is_(None))
                .order_by(
                    JobRecord.status.in_(ACTIVE).desc(),
                    JobRecord.created_at.desc(),
                    JobRecord.id.desc(),
                )
                .limit(limit)
                .offset(offset)
            ).all()
            return [
                JobSummary(
                    **public_job(self._with_progress(_stored(row))).model_dump(),
                    song_title=title,
                )
                for row, title in rows
            ]

    def submit(
        self, song_id: str, request: JobRequest, configuration: GenerationConfiguration
    ) -> Job:
        with self.library._write() as session:
            song = session.get(SongRecord, _id(song_id))
            if song is None or song.deleted_at is not None:
                raise NotFound("Unknown song")
            previous = session.scalar(
                select(JobRecord).where(JobRecord.request_id == request.request_id)
            )
            if previous is not None:
                job = _stored(previous)
                if job.song_id != song_id or job.submission != request:
                    raise Conflict("Request ID was already used for different work")
                return public_job(job)
            if session.scalar(
                select(JobRecord.id)
                .where(JobRecord.billing_status == BillingStatus.UNKNOWN)
                .limit(1)
            ):
                raise Conflict(
                    "Reconcile unknown job billing before starting more generation"
                )
            active = session.scalars(
                select(JobRecord).where(JobRecord.status.in_(ACTIVE))
            ).all()
            if len(active) >= 8 or any(row.song_id == song_id for row in active):
                raise Conflict(
                    "Song already has active work or the local queue is full"
                )
            configuration_id = _configuration_id(configuration)
            cached = (
                session.scalar(
                    select(SongVersionRecord)
                    .where(
                        SongVersionRecord.song_id == song_id,
                        SongVersionRecord.configuration_id == configuration_id,
                    )
                    .order_by(SongVersionRecord.created_at.desc(), SongVersionRecord.id)
                    .limit(1)
                )
                if not request.regenerate
                else None
            )
            if cached is not None:
                self.library.get_song_version(cached.id)
            row = JobRecord(
                id=uuid4().hex,
                request_id=request.request_id,
                song_id=song_id,
                source_sha256=song.audio_sha256,
                submission_json=request.model_dump_json(),
                configuration_json=configuration.model_dump_json(),
                configuration_id=configuration_id,
                budget_usd=request.budget_usd,
                created_at=datetime.now(UTC).isoformat(),
                status=JobStatus.COMPLETED if cached else JobStatus.QUEUED,
                cancel_requested=False,
                song_version_id=cached.id if cached else None,
                cost_usd=0.0 if cached else None,
                duration_seconds=0.0,
                billing_status=BillingStatus.NOT_STARTED,
                cleanup_confirmed=None,
                message="Reused a saved version without inference" if cached else None,
            )
            session.add(row)
            session.flush()
            return public_job(_stored(row))

    def claim(self) -> StoredJob | None:
        with self.library._write() as session:
            if session.scalar(
                select(JobRecord.id)
                .where(
                    (JobRecord.status == JobStatus.RUNNING)
                    | (JobRecord.billing_status == BillingStatus.UNKNOWN)
                )
                .limit(1)
            ):
                return None
            row = session.scalar(
                select(JobRecord)
                .join(SongRecord, JobRecord.song_id == SongRecord.id)
                .where(
                    JobRecord.status == JobStatus.QUEUED,
                    SongRecord.deleted_at.is_(None),
                )
                .order_by(JobRecord.created_at, JobRecord.id)
                .limit(1)
            )
            if row is None:
                return None
            row.status = JobStatus.RUNNING
            session.flush()
            return _stored(row)

    def cancel(self, job_id: str) -> Job:
        with self.library._write() as session:
            row = session.scalar(
                select(JobRecord)
                .join(SongRecord, JobRecord.song_id == SongRecord.id)
                .where(JobRecord.id == _id(job_id), SongRecord.deleted_at.is_(None))
            )
            if row is None:
                raise NotFound("Unknown job")
            if row.status in ACTIVE:
                row.cancel_requested = True
                if row.status == JobStatus.QUEUED:
                    row.finished_at = datetime.now(UTC).isoformat()
                    row.status = JobStatus.CANCELLED
                    row.cost_usd = 0.0
                row.message = (
                    "Cancellation requested; in-flight work may still be charged"
                )
            session.flush()
            return public_job(_stored(row))

    def record_accounting(self, job_id: str) -> None:
        directory = self.directory(job_id)
        ledgers = (directory / "ledger.json", directory / "narration/ledger.json")
        status, cost = BillingStatus.NOT_STARTED, 0.0
        cleanup = None
        duration = None
        try:
            entries = [
                entry
                for ledger in ledgers
                if ledger.exists()
                for entry in parse_job_ledger(
                    read_regular(ledger, 1024**2)
                ).root.values()
            ]
            if entries:
                known = [entry.cost for entry in entries if entry.cost is not None]
                cost = sum(known)
                if any(
                    entry.state != LedgerState.SETTLED or entry.cost is None
                    for entry in entries
                ):
                    status = BillingStatus.UNKNOWN
                    cost = None
                elif known:
                    status = BillingStatus.KNOWN
        except OSError, ValueError:
            status, cost = BillingStatus.UNKNOWN, None
        try:
            session_file = directory / "attempt" / "session.json"
            if session_file.exists():
                attempt = parse_attempt_summary(read_regular(session_file, 65536))
                cleanup = attempt.sandbox_cleanup_confirmed
                duration = attempt.elapsed_seconds
        except OSError, ValueError:
            status, cost = BillingStatus.UNKNOWN, None
        with self.library._write() as session:
            row = session.get(JobRecord, _id(job_id))
            if row is None:
                raise NotFound("Unknown job")
            row.billing_status, row.cost_usd, row.cleanup_confirmed = (
                status,
                cost,
                cleanup,
            )
            if duration is not None:
                row.duration_seconds = duration

    def finish(
        self, job_id: str, status: JobStatus, message: str | None = None
    ) -> None:
        with self.library._write() as session:
            row = session.get(JobRecord, _id(job_id))
            if row is None:
                raise NotFound("Unknown job")
            if row.status not in ACTIVE:
                return
            row.finished_at = datetime.now(UTC).isoformat()
            row.status = JobStatus.CANCELLED if row.cancel_requested else status
            row.message = message

    def publish(self, job_id: str) -> None:
        job = self.get(job_id)
        attempt = parse_attempt_summary(
            read_regular(self.directory(job.id) / "attempt/session.json", 65536)
        )
        if (
            attempt.source_sha256 != job.source_sha256
            or attempt.model != job.configuration.model.model_id
            or attempt.config != job.configuration.arrangement
        ):
            raise CorruptLibrary(
                "Accepted attempt differs from queued recording or configuration"
            )
        song = self.library.get_song(job.song_id)
        self.library.import_song_version(
            self.library.source_audio(job.song_id),
            self.directory(job.id) / "attempt" / "result",
            song.title,
            configuration=job.configuration,
            new_version=True,
            _job_id=job.id,
        )

    def recover(self) -> None:
        with Session(self.library.engine) as session:
            ids = list(
                session.scalars(
                    select(JobRecord.id)
                    .join(SongRecord, JobRecord.song_id == SongRecord.id)
                    .where(
                        JobRecord.status == JobStatus.RUNNING,
                        SongRecord.deleted_at.is_(None),
                    )
                )
            )
        for job_id in ids:
            self.record_accounting(job_id)
            job = self.get(job_id)
            result = self.directory(job_id) / "attempt" / "result"
            if not job.cancel_requested and result.is_dir():
                try:
                    self.publish(job_id)
                    continue
                except ValueError, OSError, Conflict, CorruptLibrary:
                    pass
            self.finish(
                job_id,
                JobStatus.INTERRUPTED,
                "Worker stopped. Check billing and sandbox cleanup before an explicit new job.",
            )

    def reconcile(self, job_id: str, total_cost: float) -> None:
        if not math.isfinite(total_cost) or total_cost < 0:
            raise ValueError("Use the verified finite nonnegative total model charge")
        with self.library._write() as session:
            row = session.get(JobRecord, _id(job_id))
            if row is None:
                raise NotFound("Unknown job")
            if row.status in ACTIVE:
                raise Conflict("Cannot reconcile active work")
            row.cost_usd, row.billing_status = total_cost, BillingStatus.KNOWN
            row.message = "Total model charge manually verified by operator; original receipts retained"
