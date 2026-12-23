from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from runner.arrangement.schemas import (
    AcceptedPerformance,
    ArrangementConfig,
    ArrangementStep,
    ModelConfig,
    NarrationConfig,
    ProgressMessage,
)

from .enums import (
    ArtifactKind,
    BillingStatus,
    JobStatus,
    LedgerState,
    SongVersionOrigin,
    SourceAssociation,
)


class Schema(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, allow_inf_nan=False
    )


class ApiError(Schema):
    detail: str


class GenerationConfiguration(Schema):
    model: ModelConfig
    arrangement: ArrangementConfig
    narration: NarrationConfig | None = None
    # Unknown runtime revisions/configurations must not become cache hits.
    runtime_revision: str = Field(pattern=r"^[0-9a-f]{40}$")


class SongVersionProvenance(Schema):
    schema_version: int = Field(default=1, ge=1, le=1)
    origin: Literal[SongVersionOrigin.SAVED_IMPORT, SongVersionOrigin.GENERATED] = (
        SongVersionOrigin.SAVED_IMPORT
    )
    source_association: Literal[
        SourceAssociation.OPERATOR_PAIRED, SourceAssociation.PREPARED_RECORDING
    ] = SourceAssociation.OPERATOR_PAIRED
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
    offline_fixture: bool = False
    imports: bool
    models: list[ModelConfig]


class JobRequest(Schema):
    request_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    model: ModelConfig
    budget_usd: float | None = Field(default=None, gt=0)
    regenerate: bool


class Job(Schema):
    created_at: str
    finished_at: str | None = None
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    song_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    status: JobStatus
    activity: list[ArrangementStep] = Field(default_factory=list)
    narration: list[ProgressMessage] = Field(default_factory=list, max_length=64)
    song_version_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    cost_usd: float | None = Field(default=None, ge=0)
    duration_seconds: float = Field(ge=0, allow_inf_nan=False)
    billing_status: BillingStatus = BillingStatus.NOT_STARTED
    cancel_requested: bool = False
    cleanup_confirmed: bool | None = None
    message: str | None = None


class JobSummary(Job):
    song_title: str


class StoredJob(Job):
    submission: JobRequest
    configuration: GenerationConfiguration
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class WorkerSettings(Schema):
    models: list[ModelConfig] = Field(min_length=1)
    arrangement: ArrangementConfig = ArrangementConfig()
    narration: NarrationConfig | None = NarrationConfig()


class CatalogReasoning(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    supported_efforts: list[str] | None = None
    mandatory: bool = False


class CatalogArchitecture(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    input_modalities: list[str]
    output_modalities: list[str]


class CatalogPricing(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    prompt: str
    completion: str
    audio: str = "0"
    request: str = "0"


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    id: str = Field(min_length=1)
    architecture: CatalogArchitecture
    endpoints: list[str] = Field(default_factory=list)
    reasoning: CatalogReasoning | None = None
    pricing: CatalogPricing | None = None


class ModelCatalog(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    data: list[CatalogModel]


class ProviderEndpoint(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    tag: str = Field(min_length=1)
    status: int | None = None
    service_tier: str | None = None
    context_length: int = Field(gt=0)
    max_completion_tokens: int | None = Field(default=None, ge=0)
    max_prompt_tokens: int | None = Field(default=None, ge=0)
    supported_parameters: list[str]
    pricing: CatalogPricing


class ModelEndpoints(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    id: str
    architecture: CatalogArchitecture
    endpoints: list[ProviderEndpoint]


class EndpointCatalog(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)

    data: ModelEndpoints


class PreflightRequest(Schema):
    model: ModelConfig


class GenerationPreflight(Schema):
    compatible: bool
    message: str


@dataclass(frozen=True)
class PreflightEvidence:
    allowed: list[str]
    ignored: list[str]
    catalog: ModelCatalog


class ProgressLog(Schema):
    messages: list[ProgressMessage] = Field(default_factory=list, max_length=64)


class LedgerEntry(Schema):
    reserved: float | None = Field(default=None, gt=0)
    cost: float | None = Field(default=None, ge=0)
    state: LedgerState


class JobLedger(RootModel[dict[str, LedgerEntry]]):
    pass


class AttemptSummary(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")
    sandbox_cleanup_confirmed: bool | None = None
    elapsed_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    source_sha256: str | None = None
    model: str | None = None
    config: ArrangementConfig | None = None
