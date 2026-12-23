from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from runner.arrangement.schemas import (
    AcceptedPerformance,
    ArrangementConfig,
    ModelConfig,
)

from .enums import ArtifactKind, JobStatus, SongVersionOrigin, SourceAssociation


class Schema(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, allow_inf_nan=False
    )


class ApiError(Schema):
    detail: str


class GenerationConfiguration(Schema):
    model: ModelConfig
    arrangement: ArrangementConfig
    # Unknown runtime revisions/configurations must not become cache hits.
    runtime_revision: str = Field(pattern=r"^[0-9a-f]{40}$")


class SongVersionProvenance(Schema):
    schema_version: int = Field(default=1, ge=1, le=1)
    origin: Literal[SongVersionOrigin.SAVED_IMPORT] = SongVersionOrigin.SAVED_IMPORT
    source_association: Literal[SourceAssociation.OPERATOR_PAIRED] = (
        SourceAssociation.OPERATOR_PAIRED
    )
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prepared_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    configuration: GenerationConfiguration | None = None


class SongVersionSummary(Schema):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    song_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    created_at: str
    configuration_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class SongSummary(Schema):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    title: str = Field(min_length=1, max_length=200, pattern=r"\S")
    created_at: str
    duration_seconds: float = Field(gt=0, le=900)
    sample_rate: int = Field(gt=0)
    frame_count: int = Field(gt=0)
    version_count: int = Field(ge=0)


class SongDetail(SongSummary):
    versions: list[SongVersionSummary]


class SongVersion(SongVersionSummary):
    performance: AcceptedPerformance
    provenance: SongVersionProvenance
    artifacts: dict[ArtifactKind, str]


class LibraryExport(Schema):
    schema_version: int = Field(default=2, ge=2, le=2)
    song: SongDetail


class SongVersionImportReceipt(Schema):
    song_id: str
    song_version_id: str
    reused: bool


class StudioCapabilities(Schema):
    imports: bool
    models: list[ModelConfig]


class JobRequest(Schema):
    request_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    model: ModelConfig
    budget_usd: float = Field(gt=0)
    regenerate: bool


class Job(Schema):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    song_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    status: JobStatus
    song_version_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    cost_usd: float | None = Field(default=None, ge=0)
