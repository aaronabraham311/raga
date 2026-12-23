import asyncio
import shutil
import tempfile
import wave
from collections.abc import AsyncIterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Annotated, Protocol

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.sse import EventSourceResponse

from runner.arrangement.audio import MAX_UPLOAD_BYTES
from runner.arrangement.schemas import ModelConfig
from runner.arrangement.studio_tools import MAX_SCORE_BYTES

from .jobs import ACTIVE, Jobs, public_job
from .preflight import IncompatibleGeneration, PreflightUnavailable
from .schemas import (
    ApiError,
    GenerationPreflight,
    Job,
    JobRequest,
    JobSummary,
    PreflightRequest,
    SongDetail,
    StudioCapabilities,
)
from .store import Library, NotFound


class JobService(Protocol):
    """RAG-24 worker boundary. A read-only server never dispatches paid work."""

    models: list[ModelConfig]
    offline_fixture: bool

    def submit(self, song_id: str, submission: JobRequest) -> Job: ...
    def preflight(self, song_id: str, model: ModelConfig) -> GenerationPreflight: ...
    def get(self, job_id: str) -> Job: ...
    def cancel(self, job_id: str) -> Job: ...
    def watch(self, job_id: str) -> AbstractContextManager[asyncio.Event]: ...


def _copy(upload: UploadFile, destination: Path, limit: int) -> None:
    if upload.size is None or not 0 < upload.size <= limit:
        raise HTTPException(413, "Empty or oversized file")
    with destination.open("xb") as output:
        shutil.copyfileobj(upload.file, output)


def web_router(imports: bool) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    @router.get("/capabilities", operation_id="studioCapabilities")
    def capabilities(request: Request) -> StudioCapabilities:
        service = request.app.state.jobs
        return StudioCapabilities(
            imports=imports,
            models=service.models if service else [],
            offline_fixture=service.offline_fixture if service else False,
        )

    @router.post("/songs", operation_id="uploadSong")
    def upload(
        request: Request,
        title: Annotated[str, Form(min_length=1, max_length=200)],
        audio: Annotated[UploadFile, File()],
        part: Annotated[UploadFile | None, File()] = None,
        guitar: Annotated[UploadFile | None, File()] = None,
    ) -> SongDetail:
        library: Library = request.app.state.library
        try:
            with tempfile.TemporaryDirectory(dir=library.root / ".staging") as temp:
                directory = Path(temp)
                source = directory / "source"
                _copy(audio, source, MAX_UPLOAD_BYTES)
                if part is None and guitar is None:
                    return library.import_audio(source, title)
                if part is None or guitar is None:
                    raise HTTPException(422, "Choose both arrangement files")
                _copy(part, directory / "part.json", MAX_SCORE_BYTES)
                _copy(guitar, directory / "guitar.wav", MAX_UPLOAD_BYTES)
                receipt = library.import_song_version(source, directory, title)
                return library.get_song(receipt.song_id)
        except (ValueError, EOFError, wave.Error) as exc:
            raise HTTPException(
                422, "Check the audio and any paired arrangement"
            ) from exc
        except (OSError, RuntimeError) as exc:
            raise HTTPException(503, "Could not prepare this recording") from exc

    def worker(request: Request) -> JobService:
        service = request.app.state.jobs
        if service is None:
            raise HTTPException(503, "Generation worker unavailable")
        return service

    @router.post("/songs/{song_id}/jobs", operation_id="createJob")
    def submit(song_id: str, submission: JobRequest, request: Request) -> Job:
        service = worker(request)
        if submission.model not in service.models:
            raise HTTPException(422, "Choose an available model")
        request.app.state.library.get_song(song_id)
        try:
            return service.submit(song_id, submission)
        except IncompatibleGeneration as exc:
            raise HTTPException(422, str(exc)) from exc
        except PreflightUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc

    @router.post("/songs/{song_id}/preflight", operation_id="generationPreflight")
    def preflight(
        song_id: str, submission: PreflightRequest, request: Request
    ) -> GenerationPreflight:
        service = worker(request)
        if submission.model not in service.models:
            raise HTTPException(422, "Choose an available model and reasoning level.")
        request.app.state.library.get_song(song_id)
        try:
            return service.preflight(song_id, submission.model)
        except PreflightUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc

    @router.get("/jobs", operation_id="listJobs")
    def list_jobs(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[JobSummary]:
        summaries = Jobs(request.app.state.library).list_jobs(
            limit=limit, offset=offset
        )
        service = request.app.state.jobs
        if service:
            refreshed = []
            for summary in summaries:
                try:
                    job = service.get(summary.id)
                except NotFound:
                    continue
                refreshed.append(
                    JobSummary(
                        **job.model_dump(),
                        song_title=summary.song_title,
                        created_at=summary.created_at,
                    )
                )
            summaries = refreshed
        return summaries

    @router.get("/jobs/{job_id}", operation_id="getJob")
    def get_job(job_id: str, request: Request) -> Job:
        service = request.app.state.jobs
        return (
            service.get(job_id)
            if service
            else public_job(Jobs(request.app.state.library).get(job_id))
        )

    @router.get(
        "/jobs/{job_id}/events",
        operation_id="jobEvents",
        response_class=EventSourceResponse,
    )
    async def job_events(
        request: Request, initial: Annotated[Job, Depends(get_job)]
    ) -> AsyncIterator[Job]:
        yield initial
        if initial.status not in ACTIVE or request.app.state.jobs is None:
            return
        service = worker(request)
        with service.watch(initial.id) as changed:
            previous = initial
            while True:
                changed.clear()
                try:
                    current = await asyncio.to_thread(service.get, initial.id)
                except NotFound:
                    return
                if current != previous:
                    yield current
                    previous = current
                if current.status not in ACTIVE:
                    return
                await changed.wait()

    @router.post("/jobs/{job_id}/cancel", operation_id="cancelJob")
    def cancel(job_id: str, request: Request) -> Job:
        return worker(request).cancel(job_id)

    @router.delete(
        "/songs/{song_id}",
        operation_id="deleteSong",
        status_code=204,
        responses={
            503: {"model": ApiError, "description": "Local file cleanup is pending"}
        },
    )
    def delete_song(song_id: str, request: Request) -> None:
        if not imports:
            raise HTTPException(405, "Operation disabled")
        try:
            request.app.state.library.delete_song(song_id)
        except OSError as exc:
            raise HTTPException(
                503,
                "Song removed from the library, but file cleanup is pending. Retry deletion or restart Studio after checking disk access.",
            ) from exc

    return router
