from collections.abc import Sequence
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

type JobId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class SchemaModel(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )


class VersionedModel(SchemaModel):
    v: Literal[1]

    @field_validator("v", mode="before")
    @classmethod
    def require_integer_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("schema version must be an integer")
        return value


class TranscriptionJob(VersionedModel):
    id: JobId
    task: Literal["chords", "melody"]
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
    task: Literal["melody"]
    # Uncovered intervals are rests, including the start and end of the clip.
    events: tuple[MelodyEvent, ...]

    @model_validator(mode="after")
    def require_monophonic_melody(self) -> Self:
        _validate_timeline(self.events, contiguous=False)
        return self


type Prediction = Annotated[
    ChordPrediction | MelodyPrediction, Field(discriminator="task")
]


class TranscriptionError(SchemaModel):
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
