from collections.abc import Sequence
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    model_validator,
)

from runner.enums import (
    AgentInputMode,
    AgentTool,
    ErrorCode,
    ListeningSource,
    ProviderDataCollection,
    ResultStatus,
    RunEnvironment,
    TraceEventKind,
    TranscriptionTask,
)

type JobId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class SchemaModel(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )


class VersionedModel(SchemaModel):
    v: int = Field(strict=True, ge=1, le=1)


class TranscriptionJob(VersionedModel):
    id: JobId
    task: TranscriptionTask
    duration_s: float = Field(gt=0)


class TimedEvent(SchemaModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)

    @model_validator(mode="after")
    def require_positive_interval(self) -> Self:
        if self.end <= self.start:
            raise ValueError("event end must be greater than start")
        return self


class ChordEvent(TimedEvent):
    # Concert-key symbol, or N for a no-chord span.
    chord: str = Field(
        pattern=r"^(?:N|[A-G][#b]?[A-Za-z0-9+#()°øΔ-]*(?:/[A-G][#b]?)?)$"
    )


class MelodyEvent(TimedEvent):
    midi: int = Field(ge=0, le=127)


class NoteEvent(TimedEvent):
    midi: float = Field(ge=0, le=127)


def _validate_timeline(events: Sequence[TimedEvent], *, contiguous: bool) -> None:
    previous_end = 0.0
    for index, event in enumerate(events):
        if event.start < previous_end:
            raise ValueError(f"event {index} overlaps or is out of order")
        if contiguous and event.start != previous_end:
            raise ValueError(f"gap before chord event {index}; use N for silence")
        previous_end = event.end


class ChordPrediction(VersionedModel):
    task: Literal[TranscriptionTask.CHORDS]
    events: Annotated[tuple[ChordEvent, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def require_contiguous_chords(self) -> Self:
        _validate_timeline(self.events, contiguous=True)
        return self


class ChordOnsets(
    RootModel[
        Annotated[
            tuple[tuple[Annotated[float, Field(ge=0)], str], ...], Field(min_length=1)
        ]
    ]
):
    model_config = ConfigDict(strict=True, frozen=True, allow_inf_nan=False)


class MelodyPrediction(VersionedModel):
    task: Literal[TranscriptionTask.MELODY]
    # Uncovered intervals are rests, including the start and end of the clip.
    events: tuple[MelodyEvent, ...]

    @model_validator(mode="after")
    def require_monophonic_melody(self) -> Self:
        _validate_timeline(self.events, contiguous=False)
        return self


class NotesPrediction(VersionedModel):
    task: Literal[TranscriptionTask.NOTES]
    events: tuple[NoteEvent, ...]


type Prediction = Annotated[
    ChordPrediction | MelodyPrediction | NotesPrediction, Field(discriminator="task")
]


class TranscriptionError(SchemaModel):
    code: ErrorCode
    message: Annotated[str, Field(min_length=1)]


class CompletedResult(VersionedModel):
    id: JobId
    status: Literal[ResultStatus.COMPLETE]
    prediction: Prediction


class FailedResult(VersionedModel):
    id: JobId
    status: Literal[ResultStatus.FAILED]
    error: TranscriptionError


type TranscriptionResult = Annotated[
    CompletedResult | FailedResult, Field(discriminator="status")
]


class AttemptMetadata(VersionedModel):
    trial_id: JobId
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    job: TranscriptionJob
    model: str = Field(min_length=1, max_length=200)
    dataset: str | None = Field(default=None, max_length=200)
    started_at: AwareDatetime
    environment: RunEnvironment = RunEnvironment.DEVELOPMENT
    input_mode: AgentInputMode | None = None


class ModelUsage(SchemaModel):
    reasoning_tokens: int | None = Field(default=None, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)


class ModelResponseMetadata(SchemaModel):
    status: str | None = Field(default=None, max_length=200)
    incomplete_reason: str | None = Field(default=None, max_length=200)
    finish_reason: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=200)
    provider: str | None = Field(default=None, max_length=200)
    generation_id: str | None = Field(default=None, max_length=200)


class AgentLimits(SchemaModel):
    max_turns: int = Field(default=8, gt=0)
    max_output_tokens: int = Field(default=8192, ge=16)


class RunPython(SchemaModel):
    name: Literal[AgentTool.RUN_PYTHON] = AgentTool.RUN_PYTHON
    code: str = Field(min_length=1, max_length=32768)


class Submit(SchemaModel):
    name: Literal[AgentTool.SUBMIT] = AgentTool.SUBMIT


type AgentAction = Annotated[RunPython | Submit, Field(discriminator="name")]


class ModelTurn(SchemaModel):
    action: AgentAction | None
    usage: ModelUsage
    error: str | None = None
    model_response: ModelResponseMetadata | None = None


class RouteCapabilities(SchemaModel):
    model: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    native_audio: bool
    tools: bool
    reasoning_efforts: tuple[str, ...]
    max_output_tokens: int = Field(ge=16)
    responses_api: bool = True
    source: str = Field(min_length=1)


class ProviderRouting(SchemaModel):
    only: tuple[str, ...]
    allow_fallbacks: bool = False
    require_parameters: bool = True
    data_collection: Literal[ProviderDataCollection.DENY] = ProviderDataCollection.DENY


class Listen(SchemaModel):
    name: Literal[AgentTool.LISTEN] = AgentTool.LISTEN
    source: ListeningSource
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class TranscriptionTurn(SchemaModel):
    text: str | None = None
    action: (
        Annotated[RunPython | Submit | Listen, Field(discriminator="name")] | None
    ) = None
    usage: ModelUsage
    model_response: ModelResponseMetadata | None = None
    error: str | None = None


class TranscriptionObservation(SchemaModel):
    action: Annotated[RunPython | Submit | Listen, Field(discriminator="name")]
    output: str
    exit_code: int


class TraceEvent(VersionedModel):
    seq: int = Field(ge=1)
    at: AwareDatetime
    kind: TraceEventKind
    call_id: JobId | None = None
    text: str | None = Field(default=None, max_length=32768)
    usage: ModelUsage | None = None
    exit_code: int | None = None
    model_response: ModelResponseMetadata | None = None


class Grade(VersionedModel):
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    prediction_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    scorer: JobId
    scorer_version: JobId
    metrics: dict[str, float]
