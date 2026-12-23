from typing import Annotated, Literal

from pydantic import Field

from evals.baselines.enums import BaselineDevice, BaselineKind, NoteSerialization
from evals.schemas import SHA256, FrozenFile
from runner.schemas import (
    ChordPrediction,
    NotesPrediction,
    SchemaModel,
    TimedEvent,
    VersionedModel,
)

type BaselinePrediction = Annotated[
    ChordPrediction | NotesPrediction, Field(discriminator="task")
]


class BasicPitchSettings(SchemaModel):
    checkpoint: str = Field(min_length=1)
    onset_threshold: float = Field(default=0.5, ge=0, le=1)
    frame_threshold: float = Field(default=0.3, ge=0, le=1)
    minimum_note_length_ms: float = Field(default=127.70, gt=0)
    melodia_trick: bool = True


class NativeNoteEvent(TimedEvent):
    midi: float = Field(ge=0, le=127)
    amplitude: float = Field(ge=0, le=1)
    pitch_bends: tuple[int, ...] | None = None


class NoteRuntime(SchemaModel):
    serialization: NoteSerialization = NoteSerialization.ONNX
    device: Literal[BaselineDevice.CPU] = BaselineDevice.CPU
    engine_version: str = Field(min_length=1)
    package_version: str = Field(min_length=1)
    platform: str = Field(min_length=1)
    machine: str = Field(min_length=1)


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
    basic_pitch: BasicPitchSettings | None = None


class BaselineSet(VersionedModel):
    systems: Annotated[tuple[BaselineConfig, ...], Field(min_length=1)]


class ArchivedPrediction(SchemaModel):
    audio_sha256: SHA256
    prediction: BaselinePrediction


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
    preprocessing_s: float | None = Field(default=0, ge=0)
    inference_s: float = Field(default=0, ge=0)
    decoding_s: float = Field(default=0, ge=0)
    inference_includes_preprocessing: bool = False
    notes: tuple[NativeNoteEvent, ...] | None = None
    native_output: FrozenFile | None = None
    runtime: NoteRuntime | None = None
    raw_response: str | None = None


class BaselineReceipt(SchemaModel):
    model: str
    kind: BaselineKind
    audio_sha256: SHA256
    latency_s: float = Field(ge=0)
    initialization_s: float = Field(ge=0)
    preprocessing_s: float | None = Field(ge=0)
    inference_s: float = Field(ge=0)
    decoding_s: float = Field(default=0, ge=0)
    inference_includes_preprocessing: bool = False
    prediction: BaselinePrediction | None = None
    raw_lab: str | None = None
    raw_worker_json: str | None = None
    native_notes: tuple[NativeNoteEvent, ...] | None = None
    native_output: FrozenFile | None = None
    runtime: NoteRuntime | None = None
    basic_pitch: BasicPitchSettings | None = None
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
    url: str | None = Field(default=None, pattern=r"^https://huggingface\.co/")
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
    notes_only: bool = False
