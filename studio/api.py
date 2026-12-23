import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from runner.arrangement.audio import MAX_UPLOAD_BYTES

from .enums import ArtifactKind
from .schemas import ApiError, SongDetail, SongSummary, SongVersion, WorkerSettings
from .store import Conflict, CorruptLibrary, Library, NotFound
from .web import JobService, web_router
from .worker import GenerationWorker

UI_ORIGINS = (
    "http://127.0.0.1:3000",
    "http://localhost:3000",
)


def create_app(
    directory: Path | None = None,
    *,
    allow_imports: bool = False,
    jobs: JobService | None = None,
    web: bool = False,
    port: int = 8000,
    generation: WorkerSettings | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.library = Library(directory)
        worker = GenerationWorker(app.state.library, generation) if generation else None
        app.state.jobs = worker or jobs
        try:
            if worker is not None:
                worker.start()
            yield
        finally:
            if worker is not None:
                await asyncio.to_thread(worker.close)
            app.state.library.close()

    app = FastAPI(
        title="Raga Studio local library",
        version="1.0.0",
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url=None,
        lifespan=lifespan,
        responses={code: {"model": ApiError} for code in (403, 404, 409, 422)},
    )
    origins = (*UI_ORIGINS, f"http://localhost:{port}", f"http://127.0.0.1:{port}")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(origins),
        allow_methods=["GET", "HEAD"],
        allow_headers=["Range", "If-Range"],
        expose_headers=["Accept-Ranges", "Content-Range", "Content-Length", "ETag"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def local_access(request: Request, call_next):
        if (
            request.client is None
            or request.client.host not in ("127.0.0.1", "::1")
            or (
                request.headers.get("sec-fetch-site") == "cross-site"
                and "origin" not in request.headers
            )
            or (
                "origin" in request.headers and request.headers["origin"] not in origins
            )
        ):
            return JSONResponse({"detail": "Local access only"}, status_code=403)
        if request.method in ("POST", "DELETE"):
            upload = request.url.path.rstrip("/") == "/api/v1/songs"
            if ((upload or request.method == "DELETE") and not allow_imports) or (
                request.method == "POST"
                and not upload
                and getattr(app.state, "jobs", None) is None
            ):
                return JSONResponse({"detail": "Operation disabled"}, status_code=405)
            if (
                request.headers.get("origin") not in origins
                or request.headers.get("x-raga-studio") != "1"
                or request.headers.get("sec-fetch-site") == "cross-site"
            ):
                return JSONResponse({"detail": "Studio only"}, status_code=403)
            # Reject unbounded bodies before multipart parsing or disk spooling.
            limit = MAX_UPLOAD_BYTES + 48 * 1024**2 if upload else 16384
            size = request.headers.get("content-length", "")
            if request.method == "POST" and (
                not size.isdecimal()
                or len(size) > 10
                or int(size) > limit
                or "transfer-encoding" in request.headers
            ):
                return JSONResponse({"detail": "Invalid upload size"}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(NotFound)
    async def missing(request: Request, exc: NotFound):
        return JSONResponse({"detail": "Library item not found"}, status_code=404)

    @app.exception_handler(CorruptLibrary)
    async def corrupt(request: Request, exc: CorruptLibrary):
        return JSONResponse(
            {"detail": "Library artifact is missing or corrupt"}, status_code=409
        )

    @app.exception_handler(Conflict)
    async def conflict(request: Request, exc: Conflict):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        # Do not echo untrusted identifiers or parser input into browser errors.
        return JSONResponse({"detail": "Invalid request parameters"}, status_code=422)

    @app.get("/api/v1/songs", operation_id="listSongs")
    def list_songs(
        request: Request,
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> list[SongSummary]:
        return request.app.state.library.list_songs(limit=limit, offset=offset)

    @app.get("/api/v1/songs/{song_id}", operation_id="getSong")
    def get_song(song_id: str, request: Request) -> SongDetail:
        return request.app.state.library.get_song(song_id)

    @app.get("/api/v1/song-versions/{song_version_id}", operation_id="getSongVersion")
    def get_song_version(song_version_id: str, request: Request) -> SongVersion:
        return request.app.state.library.get_song_version(song_version_id)

    @app.head(
        "/api/v1/song-versions/{song_version_id}/artifacts/{kind}",
        operation_id="headSongVersionArtifact",
        response_class=FileResponse,
    )
    @app.get(
        "/api/v1/song-versions/{song_version_id}/artifacts/{kind}",
        operation_id="getSongVersionArtifact",
        response_class=FileResponse,
        responses={
            200: {
                "description": "Validated file; WAV responses support byte ranges",
                "content": {
                    "audio/wav": {"schema": {"type": "string", "format": "binary"}},
                    "application/json": {
                        "schema": {"type": "string", "format": "binary"}
                    },
                },
            },
            206: {"description": "Partial file content"},
            416: {"description": "Unsatisfiable byte range"},
        },
    )
    def get_song_version_artifact(
        song_version_id: str, kind: ArtifactKind, request: Request
    ):
        path = request.app.state.library.song_version_artifact(song_version_id, kind)
        audio = kind in (ArtifactKind.SOURCE, ArtifactKind.GUITAR)
        return FileResponse(
            path, media_type="audio/wav" if audio else "application/json"
        )

    app.include_router(web_router(allow_imports))
    if web:
        directory_path = Path(__file__).resolve().parents[1] / "client" / "out"
        app.mount("/", StaticFiles(directory=directory_path, html=True))
    return app
