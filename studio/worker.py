import asyncio
import fcntl
import hashlib
import json
import os
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from runner.arrangement.audio import MAX_UPLOAD_BYTES
from runner.arrangement.model import (
    Budget,
    OpenRouterPythonModel,
    ProviderRejected,
    api,
)
from runner.arrangement.schemas import ArrangementStep
from runner.arranger import run_arrangement
from runner.tracing import redact

from .enums import JobStatus
from .files import read_regular
from .jobs import Jobs, public_job
from .schemas import GenerationConfiguration, Job, JobRequest, StoredJob, WorkerSettings
from .store import Conflict, CorruptLibrary, Library


def runtime_revision() -> str:
    root = Path(__file__).resolve().parents[1]
    paths = [root / "uv.lock"]
    for name in ("runner", "studio"):
        paths.extend(
            path for path in (root / name).rglob("*") if path.suffix in (".py", ".txt")
        )
    identity = hashlib.sha256()
    for path in sorted(paths):
        identity.update(str(path.relative_to(root)).encode() + b"\0")
        identity.update(path.read_bytes() + b"\0")
    return identity.hexdigest()[:40]


def execute_job(
    library: Library,
    job: StoredJob,
    cancelled: Callable[[], bool],
    progress: Callable[[ArrangementStep], None] | None = None,
) -> None:
    if job.configuration.runtime_revision != runtime_revision():
        raise RuntimeError("Runtime changed after this job was queued")
    source = read_regular(library.source_audio(job.song_id), MAX_UPLOAD_BYTES)
    if hashlib.sha256(source).hexdigest() != job.source_sha256:
        raise CorruptLibrary("Job recording changed")
    if cancelled():
        raise KeyboardInterrupt
    directory = library.root / "jobs" / job.id
    directory.mkdir(mode=0o700, exist_ok=True)
    catalog = api("models")["data"]
    entry = next(
        (row for row in catalog if row["id"] == job.configuration.model.model_id), None
    )
    if entry is None:
        raise ValueError("Configured model is absent from the current catalog")
    if "audio" not in entry.get("architecture", {}).get("input_modalities", []):
        raise ValueError(
            "Choose a model with native audio input for the arrangement studio"
        )
    (directory / "catalog.json").write_text(json.dumps(entry, indent=2))
    request = OpenRouterPythonModel(
        config=job.configuration.model,
        request_prefix=job.id,
        folder=directory / "attempt",
        budget=Budget(directory, job.submission.budget_usd),
        catalog_entry=entry,
    )
    run_arrangement(
        source,
        job.configuration.model.model_id,
        directory / "attempt",
        request,
        config=job.configuration.arrangement,
        cancelled=cancelled,
        progress=progress,
    )


class GenerationWorker:
    offline_fixture = False

    def __init__(
        self,
        library: Library,
        settings: WorkerSettings,
        *,
        execute: Callable[
            [Library, StoredJob, Callable[[], bool], Callable[[ArrangementStep], None]],
            None,
        ] = execute_job,
    ):
        self.library, self.settings, self.execute = library, settings, execute
        self.models = settings.models
        self.jobs = Jobs(library)
        self.revision = runtime_revision()
        self.stopping = threading.Event()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self.lock = None
        self._activity_lock = threading.Lock()
        self._activity: dict[str, list[ArrangementStep]] = {}
        self._listeners: dict[str, dict[asyncio.Event, asyncio.AbstractEventLoop]] = {}

    def start(self) -> None:
        if self.thread is not None:
            raise RuntimeError("Worker already started")
        descriptor = os.open(
            self.library.root / ".worker.lock",
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
        )
        self.lock = os.fdopen(descriptor, "r+")
        try:
            fcntl.flock(self.lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.jobs.recover()
            self.thread = threading.Thread(
                target=self._run, name="raga-worker", daemon=True
            )
            self.thread.start()
        except BaseException:
            self.lock.close()
            self.lock = None
            raise

    def close(self) -> None:
        self.stopping.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join()
        if self.lock is not None:
            self.lock.close()
            self.lock = None

    def submit(self, song_id: str, submission: JobRequest) -> Job:
        if self.stopping.is_set() or self.thread is None or not self.thread.is_alive():
            raise Conflict("Generation worker is stopped")
        if submission.model not in self.models:
            raise ValueError("Choose an available model")
        configuration = GenerationConfiguration(
            model=submission.model,
            arrangement=self.settings.arrangement,
            runtime_revision=self.revision,
        )
        job = self.jobs.submit(song_id, submission, configuration)
        self.wake.set()
        return job

    def get(self, job_id: str) -> Job:
        job = public_job(self.jobs.get(job_id))
        if job.status == JobStatus.RUNNING:
            with self._activity_lock:
                job.activity.extend(self._activity.get(job_id, []))
        return job

    @contextmanager
    def watch(self, job_id: str) -> Generator[asyncio.Event]:
        changed = asyncio.Event()
        with self._activity_lock:
            self._listeners.setdefault(job_id, {})[changed] = asyncio.get_running_loop()
        try:
            yield changed
        finally:
            with self._activity_lock:
                del self._listeners[job_id][changed]
                if not self._listeners[job_id]:
                    del self._listeners[job_id]

    def _notify(self, job_id: str) -> None:
        with self._activity_lock:
            for changed, loop in self._listeners.get(job_id, {}).items():
                if not loop.is_closed():
                    loop.call_soon_threadsafe(changed.set)

    def _report(self, job_id: str, step: ArrangementStep) -> None:
        with self._activity_lock:
            recent = self._activity.setdefault(job_id, [])
            recent.append(step)
            del recent[:-4]
        self._notify(job_id)

    def cancel(self, job_id: str) -> Job:
        job = self.jobs.cancel(job_id)
        self._notify(job_id)
        self.wake.set()
        return job

    def _cancelled(self, job_id: str) -> bool:
        return self.stopping.is_set() or self.jobs.get(job_id).cancel_requested

    def _attempt(self, job: StoredJob) -> None:
        directory = self.jobs.directory(job.id)
        directory.mkdir(mode=0o700, exist_ok=True)
        outcome = JobStatus.FAILED
        message = (
            "Generation ended without an accepted arrangement. Check local diagnostics."
        )
        try:
            if job.configuration.model not in self.models:
                raise ValueError("Queued model is no longer enabled by the operator")
            self.execute(
                self.library,
                job,
                partial(self._cancelled, job.id),
                partial(self._report, job.id),
            )
        except KeyboardInterrupt:
            outcome = JobStatus.CANCELLED
            message = "Stopped at an action boundary; check recorded usage and cleanup"
        except Exception as exc:
            (directory / "error.txt").write_text(redact(str(exc))[:4000])
            message = "Generation failed. Check local diagnostics, model configuration and billing before an explicit new job."
            if isinstance(exc, ProviderRejected):
                message = (
                    "OpenRouter declined the request (HTTP 402). Check account credits and in-flight limits, then wait before an explicit new job. Nothing will retry automatically."
                    if exc.status_code == 402
                    else f"OpenRouter declined the request (HTTP {exc.status_code}). Check credentials and model access before an explicit new job. Nothing will retry automatically."
                )
        finally:
            self.jobs.record_accounting(job.id)
        if self._cancelled(job.id) or outcome == JobStatus.CANCELLED:
            self.jobs.finish(
                job.id,
                JobStatus.CANCELLED,
                "Cancelled before publication; earlier versions remain available",
            )
            return
        if (directory / "attempt/result").is_dir():
            try:
                self.jobs.publish(job.id)
                return
            except ValueError, OSError, Conflict, CorruptLibrary:
                message = "Could not accept the generated arrangement. Check local diagnostics."
        self.jobs.finish(job.id, outcome, message)

    def _run(self) -> None:
        while not self.stopping.is_set():
            job = self.jobs.claim()
            if job is None:
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            self._notify(job.id)
            try:
                self._attempt(job)
            finally:
                with self._activity_lock:
                    self._activity.pop(job.id, None)
                self._notify(job.id)
