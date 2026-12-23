from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from runner.arrangement.schemas import (
    AcceptedPerformance,
    ArrangementConfig,
    ModelConfig,
)

from .enums import ArtifactKind, ResultOrigin, SourceAssociation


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


class Provenance(Schema):
    schema_version: int = Field(default=1, ge=1, le=1)
    origin: Literal[ResultOrigin.SAVED_IMPORT] = ResultOrigin.SAVED_IMPORT
    source_association: Literal[SourceAssociation.OPERATOR_PAIRED] = (
        SourceAssociation.OPERATOR_PAIRED
    )
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    prepared_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    configuration: GenerationConfiguration | None = None


class ResultSummary(Schema):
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
    result_count: int = Field(ge=0)


class SongDetail(SongSummary):
    results: list[ResultSummary]


class ResultDetail(ResultSummary):
    performance: AcceptedPerformance
    provenance: Provenance
    artifacts: dict[ArtifactKind, str]


class LibraryExport(Schema):
    schema_version: int = Field(default=1, ge=1, le=1)
    song: SongDetail


class ImportReceipt(Schema):
    song_id: str
    result_id: str
    reused: bool
