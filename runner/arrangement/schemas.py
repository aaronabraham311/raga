from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from runner.enums import (
    ArrangementStage,
    AudioFormat,
    PerformanceArtifact,
    ProviderDataCollection,
    RequestState,
)
from runner.schemas import ChordEvent, TimedEvent


class ArrangementStep(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    stage: ArrangementStage
    turn: int | None = Field(default=None, ge=1)
    clip_seconds: float | None = Field(default=None, gt=0)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ActionPlayback(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    source_recording: bool
    start_seconds: float = Field(ge=0)
    duration_seconds: float = Field(gt=0, le=25.001)


class ActionObservation(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    turn: int = Field(ge=1)
    code: str
    output: str
    error: str = ""
    playback: ActionPlayback | None = None
    submitted: bool = False


class ProgressMessage(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    turn: int = Field(ge=1)
    text: str = Field(min_length=1, max_length=300, pattern=r"\S")
    error: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class NarrationConfig(BaseModel):
    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", allow_inf_nan=False
    )

    model_id: str = Field(default="openai/gpt-6-luna", min_length=1)
    budget_usd: float = Field(default=0.05, gt=0, le=0.05)


class ArrangementConfig(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )

    max_actions: int = Field(default=21, gt=0)
    max_output_tokens: int = Field(default=16384, gt=0)
    command_timeout_seconds: int = Field(default=65, gt=0)
    memory_limit_mib: int = Field(default=1536, gt=0)
    cpu_limit: float = Field(default=2.0, gt=0)
    lifetime_seconds: int = Field(default=1800, gt=0)
    single_threaded: bool = True


class ModelConfig(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )

    model_id: str = Field(min_length=1)
    provider: str | None = Field(default=None, min_length=1)
    reasoning_effort: str | None = Field(default="low", min_length=1)


class MaxPrice(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )

    prompt: float | int = Field(ge=0)
    completion: float | int = Field(ge=0)
    request: float | int = Field(ge=0)


class ProviderRule(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    require_parameters: bool
    allow_fallbacks: bool
    data_collection: ProviderDataCollection
    max_price: MaxPrice
    only: list[Annotated[str, Field(min_length=1)]] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    ignore: list[Annotated[str, Field(min_length=1)]] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class UsageFields(BaseModel):
    # The provider controls additional usage fields; preserve unknown JSON data.
    model_config = ConfigDict(
        strict=True, extra="allow", frozen=True, allow_inf_nan=False
    )


class CacheWriteTokenDetails(UsageFields):
    ttl_12h_tokens: int | None = Field(default=None, ge=0)
    ttl_30m_tokens: int | None = Field(default=None, ge=0)


class InputTokenDetails(UsageFields):
    cached_tokens: int | None = Field(default=None, ge=0)
    cache_write_tokens: int | None = Field(default=None, ge=0)
    cache_write_tokens_details: CacheWriteTokenDetails | None = None


class OutputTokenDetails(UsageFields):
    reasoning_tokens: int | None = Field(default=None, ge=0)


class UsageCostDetails(UsageFields):
    upstream_inference_cost: float | int | None = None
    upstream_inference_input_cost: float | int | None = None
    upstream_inference_output_cost: float | int | None = None


class RequestUsage(UsageFields):
    cost: float | int | None = Field(default=None, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    input_tokens_details: InputTokenDetails | None = None
    output_tokens_details: OutputTokenDetails | None = None
    prompt_tokens_details: InputTokenDetails | None = None
    completion_tokens_details: OutputTokenDetails | None = None
    cost_details: UsageCostDetails | None = None
    is_byok: bool | None = None


class IncompleteResponseDetails(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow", frozen=True)

    reason: str | None = None


class RequestReceipt(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", validate_assignment=True, allow_inf_nan=False
    )

    id: str = Field(min_length=1)
    model: str = Field(min_length=1)
    config: ModelConfig
    prompt: str
    audio_sha256: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    provider_rule: ProviderRule
    max_output_tokens: int = Field(gt=0)
    state: RequestState = RequestState.PENDING
    cost: float | None = Field(default=None, ge=0)
    generation: str | None = None
    response_status: str | None = None
    incomplete_details: IncompleteResponseDetails | None = None
    actual_model: str | None = None
    usage: RequestUsage | None = None
    reply: str | None = None
    http: int | None = Field(default=None, ge=100, le=599)
    error: str | None = None
    receipt_error: str | None = None
    seconds: float | None = Field(default=None, ge=0)


# The positional representation deliberately mirrors the agent's JSON array.
# Integral floats for string and fret were accepted by the original renderer.
type GuitarEvent = tuple[
    Annotated[float, Field(ge=0, allow_inf_nan=False)],
    Annotated[int | float, Field(ge=1, le=6, multiple_of=1)],
    Annotated[int | float, Field(ge=0, le=24, multiple_of=1)],
    Annotated[float, Field(ge=0.005, le=30, allow_inf_nan=False)],
    Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)],
]


class PerformanceMeasure(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )

    start: float = Field(ge=0)
    end: float = Field(gt=0)
    numerator: int = Field(ge=1, le=32)
    denominator: int = Field(ge=1, le=64)


class PerformanceChord(ChordEvent):
    frets: list[Annotated[int, Field(ge=-1, le=24)]] | None = Field(
        default=None,
        min_length=6,
        max_length=6,
        exclude_if=lambda value: value is None,
        description="Low E to high E, relative to the capo. -1 mutes a string and 0 is open.",
    )
    fingers: list[Annotated[int, Field(ge=0, le=4)]] | None = Field(
        default=None,
        min_length=6,
        max_length=6,
        exclude_if=lambda value: value is None,
        description="Low E to high E, 1–4 for fretted strings and 0 for open or muted strings.",
    )


class PerformanceSection(TimedEvent):
    name: str = Field(pattern=r"\S", max_length=80)


class PerformanceGuide(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    capo: int = Field(default=0, ge=0, le=7)
    guide: str = Field(pattern=r"\S")
    measures: list[PerformanceMeasure] = Field(min_length=1, max_length=10000)
    chords: list[PerformanceChord] = Field(default_factory=list, max_length=30000)
    sections: list[PerformanceSection] = Field(default_factory=list, max_length=10000)


class PerformanceSubmission(PerformanceGuide):
    events: list[GuitarEvent] = Field(max_length=30000)


class WideSpanExample(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    time: float = Field(ge=0)
    frets: list[int] = Field(max_length=6)
    span: int = Field(ge=0, le=24)


class RenderMetrics(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    duration: float = Field(gt=0, le=900)
    requested_notes: int = Field(ge=0, le=30000)
    valid_notes: int = Field(ge=0, le=30000)
    invalid_notes: int = Field(ge=0, le=0)
    invalid_indices: list[int] = Field(max_length=0)
    same_string_overlaps: int = Field(ge=0)
    wide_span_attacks: int = Field(ge=0)
    max_fret_span: int = Field(ge=0, le=24)
    wide_span_examples: list[WideSpanExample] = Field(max_length=20)
    max_polyphony: int = Field(ge=0, le=6)
    peak: float = Field(ge=0, le=1)
    rms: float = Field(ge=0, le=1)


class PerformanceDiagnostics(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    relative_max_fret_span: int = Field(ge=0, le=24)


class AcceptedPerformance(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    schema_version: int = Field(ge=2, le=2)
    audio_file: Literal[PerformanceArtifact.GUITAR]
    audio_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    score: PerformanceGuide
    events: list[GuitarEvent] = Field(max_length=30000)
    diagnostics: PerformanceDiagnostics
    metrics: RenderMetrics


@dataclass(frozen=True, slots=True)
class AudioMetadata:
    sha256: str
    sample_rate: int
    channels: int
    frame_count: int
    duration_seconds: float


@dataclass(frozen=True, slots=True)
class PreparedAudio:
    source_sha256: str
    source_format: AudioFormat
    source_sample_rate: int
    source_channels: int
    wav: bytes
    metadata: AudioMetadata
