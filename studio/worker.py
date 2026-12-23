import asyncio
import fcntl
import hashlib
import json
import logging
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
    RequestNotDispatched,
    api,
)
from runner.arrangement.narration import Narrator
from runner.arrangement.schemas import ArrangementStep, ModelConfig, ProgressMessage
from runner.arranger import run_arrangement, save
from runner.tracing import redact

from .enums import JobStatus
from .files import read_regular
from .jobs import Jobs, public_job
from .preflight import IncompatibleGeneration, check_generation
from .schemas import (
    GenerationConfiguration,
    GenerationPreflight,
    Job,
    JobRequest,
    ProgressLog,
    StoredJob,
    WorkerSettings,
)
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


def _publish_progress(
    library: Library,
    job_id: str,
    notify: Callable[[], None] | None,
    message: ProgressMessage,
) -> None:
    jobs = Jobs(library)
    messages = {item.turn: item for item in jobs.get(job_id).narration}
    if previous := messages.get(message.turn):
        message = message.model_copy(update={"created_at": previous.created_at})
    messages[message.turn] = message
    log = ProgressLog(
        messages=sorted(messages.values(), key=lambda item: item.turn)[-64:]
    )
    save(jobs.directory(job_id) / "progress.json", log.model_dump(mode="json"))
    if notify:
        notify()


def _narration_api(
    stopped: threading.Event, cancelled: Callable[[], bool], path, body=None, **kwargs
):
    if body is not None and (stopped.is_set() or cancelled()):
        raise RequestNotDispatched
    return api(path, body, timeout=8, **kwargs)


def _create_narrator(
    library: Library, job: StoredJob, catalog: list, cancelled, notify
):
    configuration = job.configuration.narration
    if configuration is None:
        return None, 0.0
    try:
        entry = next(row for row in catalog if row["id"] == configuration.model_id)
        rates = entry["pricing"]
        if not (
            0 <= float(rates["prompt"]) <= 1e-7
            and 0 <= float(rates["completion"]) <= 5e-7
        ):
            return None, 0.0
        directory = library.root / "jobs" / job.id / "narration"
        directory.mkdir(mode=0o700, exist_ok=True)
        allocation = (
            min(configuration.budget_usd, job.submission.budget_usd / 10)
            if job.submission.budget_usd is not None
            else None
        )
        stopped = threading.Event()
        transport = partial(_narration_api, stopped, cancelled)
        request = OpenRouterPythonModel(
            config=ModelConfig(
                model_id=configuration.model_id, reasoning_effort="none"
            ),
            request_prefix=job.id + "-narration",
            folder=directory,
            budget=Budget(directory, allocation, transport=transport),
            catalog_entry=entry,
            transport=transport,
        )
        return Narrator(
            request,
            partial(_publish_progress, library, job.id, notify),
            cancelled,
            stopped,
        ), allocation or 0.0
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "Narration unavailable: %s", type(exc).__name__
        )
        return None, 0.0


def execute_job(
    library: Library,
    job: StoredJob,
    cancelled: Callable[[], bool],
    progress: Callable[[ArrangementStep], None] | None = None,
    notify: Callable[[], None] | None = None,
) -> None:
    if job.configuration.runtime_revision != runtime_revision():
        raise RuntimeError("Runtime changed after this job was queued")
    source = read_regular(library.source_audio(job.song_id), MAX_UPLOAD_BYTES)
    if hashlib.sha256(source).hexdigest() != job.source_sha256:
        raise CorruptLibrary("Job recording changed")
    if cancelled():
        raise KeyboardInterrupt
    routes = check_generation(
        job.configuration.model,
        job.configuration.arrangement,
        library.source_audio(job.song_id),
        partial(api, timeout=8),
    )
    directory = library.root / "jobs" / job.id
    directory.mkdir(mode=0o700, exist_ok=True)
    catalog = [model.model_dump(mode="json") for model in routes.catalog.data]
    entry = next(
        row for row in catalog if row["id"] == job.configuration.model.model_id
    )
    (directory / "catalog.json").write_text(json.dumps(entry, indent=2))
    narrator, allocation = _create_narrator(library, job, catalog, cancelled, notify)
    request = OpenRouterPythonModel(
        config=job.configuration.model,
        allowed_providers=routes.allowed,
        ignored_providers=routes.ignored or None,
        request_prefix=job.id,
        folder=directory / "attempt",
        budget=Budget(
            directory,
            job.submission.budget_usd - allocation
            if job.submission.budget_usd is not None
            else None,
        ),
        catalog_entry=entry,
    )
    try:
        run_arrangement(
            source,
            job.configuration.model.model_id,
            directory / "attempt",
            request,
            config=job.configuration.arrangement,
            cancelled=cancelled,
            progress=progress,
            observe=narrator.submit if narrator else None,
        )
    finally:
        if narrator:
            narrator.close()


class GenerationWorker:
    offline_fixture = False

    def __init__(
        self,
        library: Library,
        settings: WorkerSettings,
        *,
        execute: Callable[
            [
                Library,
                StoredJob,
                Callable[[], bool],
                Callable[[ArrangementStep], None],
                Callable[[], None],
            ],
            None,
        ] = execute_job,
        catalog_transport: Callable[[str], object] | None = None,
    ):
        self.library, self.settings, self.execute = library, settings, execute
        self.models = settings.models
        self.catalog_transport = catalog_transport or partial(api, timeout=8)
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
        result = self.preflight(song_id, submission.model)
        if not result.compatible:
            raise IncompatibleGeneration(result.message)
        if self.stopping.is_set():
            raise Conflict("Generation worker is stopped")
        configuration = GenerationConfiguration(
            model=submission.model,
            arrangement=self.settings.arrangement,
            narration=self.settings.narration,
            runtime_revision=self.revision,
        )
        job = self.jobs.submit(song_id, submission, configuration)
        self.wake.set()
        return job

    def preflight(self, song_id: str, model: ModelConfig) -> GenerationPreflight:
        if model not in self.models:
            raise IncompatibleGeneration(
                "Choose an available model and reasoning level."
            )
        try:
            check_generation(
                model,
                self.settings.arrangement,
                self.library.source_audio(song_id),
                self.catalog_transport,
            )
        except IncompatibleGeneration as exc:
            return GenerationPreflight(compatible=False, message=str(exc))
        return GenerationPreflight(
            compatible=True,
            message="No known incompatibilities found. Provider availability and arrangement quality can still vary.",
        )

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
                partial(self._notify, job.id),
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
