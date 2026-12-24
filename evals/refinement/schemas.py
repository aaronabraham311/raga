from typing import Literal

from pydantic import Field

from evals.refinement.enums import Arm, Decision, TargetKind
from evals.schemas import SHA256, NonEmptyString
from runner.enums import TranscriptionTask
from runner.schemas import ChordPrediction, ModelUsage, NotesPrediction, SchemaModel


class Pair(SchemaModel):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    task: Literal[TranscriptionTask.NOTES, TranscriptionTask.CHORDS]
    audio: NonEmptyString
    wav_sha256: SHA256
    draft: NonEmptyString
    draft_sha256: SHA256
    review_order: tuple[Arm, Arm]


class Window(SchemaModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class Target(SchemaModel):
    kind: TargetKind
    window: Window


class Plan(Window):
    alternatives: NonEmptyString
    test: NonEmptyString
    code: str = Field(min_length=1, max_length=16000)


class Packet(SchemaModel):
    duration_s: float
    draft: ChordPrediction | NotesPrediction
    observations: tuple[str, ...]
    required_window: Window | None = Field(default=None, exclude_if=lambda v: v is None)
    plan: Plan | None = None
    measurement: str | None = None


class Measurement(SchemaModel):
    output: str | None = Field(default=None, max_length=2000)
    error: str | None = None


class Review(SchemaModel):
    decision: Decision
    prediction: ChordPrediction | NotesPrediction
    error: str | None = None


class Call(SchemaModel):
    instructions: str
    packet: Packet
    max_output_tokens: int


class Receipt(SchemaModel):
    usage: ModelUsage
    seconds: float
    text: str | None
    error: str | None


class NoteChanges(SchemaModel):
    recovered: tuple[int, ...]
    lost: tuple[int, ...]


class ChordChanges(SchemaModel):
    corrected_triad_s: float
    introduced_triad_s: float


class Comparison(SchemaModel):
    standalone_usd: float | None
    gain_per_usd: dict[str, float]
    changes: NoteChanges | ChordChanges
    metrics: dict[str, float]
    change_from_draft: dict[str, float]
    failure_as_zero: dict[str, float]
    decision: Decision


class Report(SchemaModel):
    oracle_diagnostic: Target | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    id: str
    task: TranscriptionTask
    draft: dict[str, float]
    reviews: dict[Arm, Comparison]
    refocus_minus_review: dict[str, float]
    measurement_error: str | None
