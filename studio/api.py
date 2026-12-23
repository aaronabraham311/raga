from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .enums import ArtifactKind
from .schemas import ApiError, SongDetail, SongSummary, SongVersion
from .store import CorruptLibrary, Library, NotFound

UI_ORIGINS = (
    "http://127.0.0.1:3000",
    "http://localhost:3000",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
)


def create_app(directory: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.library = Library(directory)
        try:
            yield
        finally:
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
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(UI_ORIGINS),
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
                "origin" in request.headers
                and request.headers["origin"] not in UI_ORIGINS
            )
        ):
            return JSONResponse({"detail": "Local access only"}, status_code=403)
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

    return app
