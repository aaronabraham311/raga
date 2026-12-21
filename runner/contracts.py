"""Version 1 JSON contracts for clip transcription.

The request describes an anonymous audio clip. The agent submits a prediction;
the controller records a terminal result. Keep the original request alongside
the result so that predictions can be validated again after loading from disk.
All event intervals are half-open and measured in clip-relative seconds.
"""

from collections.abc import Sequence
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)

type Task = Literal["chords", "melody"]
type Mode = Literal["tools", "audio", "audio_tools"]
type JobId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
type Seconds = Annotated[float, Field(ge=0)]
type Duration = Annotated[float, Field(gt=0)]
type MidiPitch = Annotated[int, Field(ge=0, le=127)]

# Concert-key symbols use a letter root, optional accidental and quality,
# with optional slash bass. Quality interpretation belongs to the scorer.
type ChordLabel = Annotated[
    str, Field(pattern=r"^(?:N|[A-G][#b]?[A-Za-z0-9+#()°øΔ-]*(?:/[A-G][#b]?)?)$")
]


class ContractModel(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )


class VersionedModel(ContractModel):
    v: Literal[1]

    @field_validator("v", mode="before")
    @classmethod
    def require_integer_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema version must be an integer")
        return value


class TranscriptionJob(VersionedModel):
    """Agent-visible metadata; audio bytes are provided separately."""

    id: JobId
    task: Task
    duration_s: Duration
    mode: Mode


class TimedEvent(ContractModel):
    start: Seconds
    end: Seconds

    @model_validator(mode="after")
    def require_positive_interval(self) -> Self:
        if self.end <= self.start:
            raise ValueError("event end must be greater than start")
        return self


class ChordEvent(TimedEvent):
    """A sounding chord symbol, or N for a no-chord span."""

    chord: ChordLabel


class MelodyEvent(TimedEvent):
    midi: MidiPitch


def _validate_timeline(events: Sequence[TimedEvent], *, contiguous: bool) -> None:
    previous_end = 0.0
    for index, event in enumerate(events):
        if event.start < previous_end:
            raise ValueError(f"event {index} overlaps or is out of order")
        if contiguous and event.start != previous_end:
            raise ValueError(f"gap before chord event {index}; use N for silence")
        previous_end = event.end


class ChordPrediction(VersionedModel):
    task: Literal["chords"]
    events: Annotated[tuple[ChordEvent, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def require_contiguous_chords(self) -> Self:
        _validate_timeline(self.events, contiguous=True)
        return self


class MelodyPrediction(VersionedModel):
    """Monophonic notes; uncovered intervals are rests, including clip edges."""

    task: Literal["melody"]
    events: tuple[MelodyEvent, ...]

    @model_validator(mode="after")
    def require_monophonic_melody(self) -> Self:
        _validate_timeline(self.events, contiguous=False)
        return self


type Prediction = Annotated[
    ChordPrediction | MelodyPrediction, Field(discriminator="task")
]


class TranscriptionError(ContractModel):
    code: Literal["timeout", "invalid_prediction", "execution_error", "model_error"]
    message: Annotated[str, Field(min_length=1)]


class CompletedResult(VersionedModel):
    id: JobId
    status: Literal["complete"]
    prediction: Prediction


class FailedResult(VersionedModel):
    id: JobId
    status: Literal["failed"]
    error: TranscriptionError


type TranscriptionResult = Annotated[
    CompletedResult | FailedResult, Field(discriminator="status")
]

_prediction_adapter = TypeAdapter[Prediction](Prediction)
_result_adapter = TypeAdapter[TranscriptionResult](TranscriptionResult)


def validate_prediction(job: TranscriptionJob, prediction: Prediction) -> None:
    """Check a typed prediction against its trusted request metadata."""
    if prediction.task != job.task:
        raise ValueError("prediction task does not match job task")
    if prediction.events and prediction.events[-1].end > job.duration_s:
        raise ValueError("event end exceeds clip duration")
    if isinstance(prediction, ChordPrediction):
        if prediction.events[-1].end != job.duration_s:
            raise ValueError(
                "chord events must cover the entire clip; use N for silence"
            )


def parse_prediction(job: TranscriptionJob, raw_json: str | bytes) -> Prediction:
    """Validate an agent submission, including the job-dependent time bounds."""
    prediction = _prediction_adapter.validate_json(raw_json, strict=True)
    validate_prediction(job, prediction)
    return prediction


def parse_result(job: TranscriptionJob, raw_json: str | bytes) -> TranscriptionResult:
    """Reload a terminal result and verify its association with the original job."""
    result = _result_adapter.validate_json(raw_json, strict=True)
    if result.id != job.id:
        raise ValueError("result ID does not match job ID")
    if isinstance(result, CompletedResult):
        validate_prediction(job, result.prediction)
    return result
