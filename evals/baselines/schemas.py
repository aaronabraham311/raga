from typing import Annotated

from pydantic import Field

from evals.baselines.enums import BaselineKind
from evals.schemas import SHA256, FrozenFile
from runner.schemas import ChordPrediction, SchemaModel, VersionedModel


class BaselineConfig(SchemaModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    kind: BaselineKind
    weights_dir: str | None = None
    checkout: str | None = None
    python: str | None = None
    requirements: str | None = None
    archive: str | None = None
    timeout_s: float = Field(default=120, gt=0, le=600)
    assets: tuple[FrozenFile, ...] = ()
    revision: str | None = None
    environment: str | None = None


class BaselineSet(VersionedModel):
    systems: Annotated[tuple[BaselineConfig, ...], Field(min_length=1)]


class ArchivedPrediction(SchemaModel):
    audio_sha256: SHA256
    prediction: ChordPrediction


class PredictionArchive(VersionedModel):
    predictions: Annotated[tuple[ArchivedPrediction, ...], Field(min_length=1)]


class LabInterval(SchemaModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    label: str = Field(min_length=1)


class WorkerResponse(SchemaModel):
    lab: str | None = None
    error: str | None = None
    initialization_s: float = Field(default=0, ge=0)
    preprocessing_s: float = Field(default=0, ge=0)
    inference_s: float = Field(default=0, ge=0)


class BaselineReceipt(SchemaModel):
    model: str
    kind: BaselineKind
    audio_sha256: SHA256
    latency_s: float = Field(ge=0)
    initialization_s: float = Field(ge=0)
    preprocessing_s: float = Field(ge=0)
    inference_s: float = Field(ge=0)
    prediction: ChordPrediction | None = None
    raw_lab: str | None = None
    error: str | None = None


class BaselineSummary(SchemaModel):
    model: str
    kind: BaselineKind
    stratum: str
    scheduled: int = Field(ge=0)
    complete: int = Field(ge=0)
    failed: int = Field(ge=0)
    scored: int = Field(ge=0)
    coverage: float = Field(ge=0, le=1)
    macro_metrics: dict[str, float]
    metric_counts: dict[str, int]
    median_latency_s: float | None
    median_preprocessing_s: float | None
    median_inference_s: float | None
    local_api_cost_usd: float = 0.0


class ReportGroup(SchemaModel):
    dataset: str = Field(min_length=1)
    recording_id: str = Field(min_length=1)
    group: str = Field(min_length=1)


class ReportGroups(VersionedModel):
    assignments: Annotated[tuple[ReportGroup, ...], Field(min_length=1)]


class SetupCheckpoint(SchemaModel):
    path: str
    sha256: SHA256
    bytes: int | None = Field(default=None, gt=0)


class SetupSource(SchemaModel):
    kind: BaselineKind
    repository: str = Field(
        pattern=r"^https://github.com/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+$"
    )
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    directory: str
    patch: str
    patch_sha256: SHA256
    requirements: str
    requirements_sha256: SHA256
    checkpoints: tuple[SetupCheckpoint, ...]


class SetupManifest(VersionedModel):
    python: str
    platform: str
    machine: str
    systems: tuple[SetupSource, ...]
    local_weights: tuple[SetupCheckpoint, ...]


class SetupReceipt(VersionedModel):
    root: str
    python: str
    platform: str
    machine: str
    baselines: BaselineSet
    local_weights_available: bool
    chordformer_diagnostic_only: bool
