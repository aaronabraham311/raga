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


class Study5Case(SchemaModel):
    key: str
    root: str
    case_id: str
    audio_sha256: SHA256


class ReplayExpectation(SchemaModel):
    key: str
    model: str
    metrics: dict[str, float]


class Study5Import(VersionedModel):
    cases: tuple[Study5Case, ...]
    expectations: tuple[ReplayExpectation, ...]
    sources: tuple[FrozenFile, ...]
