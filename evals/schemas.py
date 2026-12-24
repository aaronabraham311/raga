from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from evals.enums import (
    DatasetSplit,
    ExecutionKind,
    ExperimentStop,
    InferenceBudgetLevel,
    InferenceLimit,
    PilotSystem,
    ReferenceExclusion,
    ScorerKind,
    TrialStatus,
)
from runner.enums import (
    AgentInputMode,
    AgentTool,
    RunEnvironment,
    TraceEventKind,
    TranscriptionMode,
    TranscriptionTask,
)
from runner.schemas import (
    AgentLimits,
    ModelResponseMetadata,
    ModelUsage,
    Prediction,
    RouteCapabilities,
    SchemaModel,
    TimedEvent,
    TranscriptionJob,
    TranscriptionObservation,
    TranscriptionResult,
    TranscriptionTurn,
    VersionedModel,
)

type SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type NonEmptyString = Annotated[str, Field(min_length=1)]


class SourceCrop(SchemaModel):
    # Half-open interval in the original recording's sample frames.
    start_frame: int = Field(ge=0)
    end_frame: int = Field(gt=0)

    @model_validator(mode="after")
    def require_positive_crop(self) -> Self:
        if self.end_frame <= self.start_frame:
            raise ValueError("crop end must be greater than start")
        return self


class ReferenceFile(SchemaModel):
    # Private annotation identity, e.g. one of vocadito's two annotators.
    id: NonEmptyString
    path: NonEmptyString
    sha256: SHA256


class DatasetCase(SchemaModel):
    # Generate once (uuid4().hex) and persist independently of source names.
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    recording_id: NonEmptyString
    group_id: NonEmptyString
    split: DatasetSplit
    source_path: NonEmptyString
    source_sha256: SHA256
    crop: SourceCrop
    task: TranscriptionTask
    prepared_pcm_sha256: SHA256
    references: Annotated[tuple[ReferenceFile, ...], Field(min_length=1)]


class DatasetManifest(VersionedModel):
    dataset: NonEmptyString
    release: NonEmptyString
    manifest_version: NonEmptyString
    provenance: NonEmptyString
    usage_rights: NonEmptyString
    preprocessing_version: int = Field(ge=1, le=1)
    cases: Annotated[tuple[DatasetCase, ...], Field(min_length=1)]


class UnscoredSpan(TimedEvent):
    reason: ReferenceExclusion


class ReferenceChord(TimedEvent):
    # N is an explicit no-chord label. Gaps are unknown.
    chord: NonEmptyString


class ReferenceNote(TimedEvent):
    # Fractional MIDI pitches preserve the precision of frequency annotations.
    midi: float = Field(ge=0, le=127)


class ChordReference(VersionedModel):
    task: Literal[TranscriptionTask.CHORDS]
    events: tuple[ReferenceChord, ...]
    unscored: tuple[UnscoredSpan, ...] = ()


class MelodyReference(VersionedModel):
    task: Literal[TranscriptionTask.MELODY]
    # Gaps outside unscored spans are rests.
    events: tuple[ReferenceNote, ...]
    unscored: tuple[UnscoredSpan, ...] = ()


class NoteReferenceEvent(ReferenceNote):
    source_start: float = Field(ge=0)
    source_end: float = Field(gt=0)
    track: int = Field(ge=0, le=5)
    source_index: int = Field(ge=0)
    onset_censored: bool
    offset_censored: bool


class NotesReference(VersionedModel):
    task: Literal[TranscriptionTask.NOTES]
    crop_start_s: float = Field(ge=0)
    events: tuple[NoteReferenceEvent, ...]
    unscored: tuple[UnscoredSpan, ...] = ()


type Reference = Annotated[
    ChordReference | MelodyReference | NotesReference, Field(discriminator="task")
]


class AAMFullAnnotation(SchemaModel):
    # The local download inventory also records ZIP member metadata.
    model_config = ConfigDict(extra="ignore")
    path: NonEmptyString
    sha256: SHA256


class AAMFullTrack(SchemaModel):
    model_config = ConfigDict(extra="ignore")
    track_id: str = Field(pattern=r"^[0-9]{4}$")
    mix_path: NonEmptyString
    sha256: SHA256
    archive: NonEmptyString
    archive_md5: str = Field(pattern=r"^[0-9a-f]{32}$")
    zip_crc32: str = Field(pattern=r"^[0-9a-f]{8}$")
    sample_rate: int = Field(gt=0)
    channels: int = Field(gt=0)
    bits_per_sample: int = Field(gt=0)
    frames: int = Field(gt=0)
    annotations: dict[str, AAMFullAnnotation]


class AAMFullInventory(SchemaModel):
    model_config = ConfigDict(extra="ignore")
    release: NonEmptyString
    source: NonEmptyString
    selected: Annotated[tuple[str, ...], Field(min_length=1)]
    verified: Annotated[tuple[AAMFullTrack, ...], Field(min_length=1)]
    failed: dict[str, str]
    pending: tuple[str, ...]


class BatchDataset(SchemaModel):
    root: NonEmptyString
    name: NonEmptyString
    manifest_sha256: SHA256
    case_ids: Annotated[tuple[str, ...], Field(min_length=1)]


class BatchPlan(VersionedModel):
    datasets: Annotated[tuple[BatchDataset, ...], Field(min_length=1)]
    split: DatasetSplit
    model: NonEmptyString
    provider: str | None
    reasoning_effort: str | None
    input_mode: AgentInputMode
    environment: RunEnvironment
    limits: AgentLimits
    capabilities: RouteCapabilities | None = None


class ChordScorerConfig(SchemaModel):
    scorer: Literal[ScorerKind.CHORDS] = ScorerKind.CHORDS
    version: NonEmptyString
    boundary_tolerances_ms: tuple[int, ...]
    boundary_projection: str = "root_and_triad"
    inversion_policy: str = "ignore_except_explicit_bass"
    no_chord_policy: str = "explicit_N"
    excluded_policy: str = "mask_and_unknown_gaps"
    rich_harmony: bool
    empty_event_f1: str = "undefined"
    mir_eval_version: str = "0.8.2"


class MelodyScorerConfig(SchemaModel):
    scorer: Literal[ScorerKind.MELODY] = ScorerKind.MELODY
    version: NonEmptyString
    onset_tolerance_ms: float
    relaxed_onset_tolerance_ms: float
    pitch_tolerance_cents: float
    offset_ratio: float
    offset_min_tolerance_ms: float
    excluded_policy: str = "mask_onsets_and_clip_offsets_by_scored_region"
    rest_policy: str = "inter_event_gaps_are_rests"
    empty_event_f1: str = "undefined"
    annotator_selection: str = "max_offset_aware_f1_whole_reference"
    mir_eval_version: str = "0.8.2"


class NotesScorerConfig(SchemaModel):
    scorer: Literal[ScorerKind.NOTES] = ScorerKind.NOTES
    version: str = "raga-notes-v1"
    onset_tolerance_ms: float = 50.0
    pitch_tolerance_cents: float = 50.0
    offset_ratio: float = 0.2
    offset_min_tolerance_ms: float = 50.0
    mir_eval_version: str = "0.8.2"
    boundary_policy: str = "scored_matches_then_boundary_explanations"
    excluded_policy: str = "fixed_reference_onset_masks"
    empty_event_f1: str = "undefined"


class ModelRoute(SchemaModel):
    model: NonEmptyString
    provider: NonEmptyString
    reasoning_effort: str | None = "low"
    max_output_tokens: int = Field(default=3000, ge=16)
    capabilities: RouteCapabilities | None = Field(
        default=None,
        description="Pinned endpoint capability snapshot with provenance; required for provider preview and execution.",
    )
    permit_audio_transfer: bool = Field(
        default=False,
        description="Explicit permission to transfer original or candidate WAVs to this model/provider.",
    )
    permit_sandbox_transfer: bool = Field(
        default=False,
        description="Explicit permission to stage source audio in the isolated Python sandbox.",
    )
    max_turns: int = Field(default=8, ge=1)
    max_tool_calls: int = Field(default=8, ge=1)
    wall_time_s: float = Field(default=300, gt=0, le=300)


class FrozenFile(SchemaModel):
    path: NonEmptyString
    sha256: SHA256


class TrialPrompt(SchemaModel):
    condition: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    text: NonEmptyString = Field(
        description="Condition prompt; autonomous and direct_multiturn modes use fixed task/schema/limits instructions."
    )
    mute_audio: bool = False
    include_audio: bool = True
    mode: TranscriptionMode = TranscriptionMode.DIRECT


class ExperimentCondition(SchemaModel):
    condition: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    prompt_condition: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Reuse a recording-specific prompt verbatim for matched controls.",
    )
    text: NonEmptyString | None = Field(
        default=None,
        description="Common instruction; recording-specific condition text takes precedence. Autonomous and direct_multiturn modes ignore custom text and use fixed task/schema/limits instructions.",
    )
    mute_audio: bool = False
    include_audio: bool = Field(
        default=True,
        description="Attach native audio on the initial model request. Python modes still stage the clip in the sandbox when false.",
    )
    mode: TranscriptionMode = TranscriptionMode.DIRECT


class ExperimentDatasetConfig(SchemaModel):
    dataset: NonEmptyString
    root: NonEmptyString = Field(
        description="Prepared manifest root; relative paths resolve from the config file."
    )
    split: DatasetSplit
    recording_ids: Annotated[tuple[NonEmptyString, ...], Field(min_length=1)]
    prompts: NonEmptyString | None = Field(
        default=None,
        description="Optional recording-prompt JSON path relative to the config. Must include every selected recording and its prepared WAV hash; overrides common condition text.",
    )


class ExperimentConfig(VersionedModel):
    experiment_id: str = Field(
        pattern=r"^[A-Za-z0-9_-]+$",
        description="Unique experiment name; namespaces trial IDs even when clips and protocol are shared.",
    )
    protocol: NonEmptyString
    stage: NonEmptyString
    execution: ExecutionKind = ExecutionKind.PROVIDER
    datasets: Annotated[tuple[ExperimentDatasetConfig, ...], Field(min_length=1)]
    conditions: Annotated[tuple[ExperimentCondition, ...], Field(min_length=1)]
    routes: Annotated[tuple[ModelRoute, ...], Field(min_length=1)]
    repeats: Annotated[tuple[Annotated[int, Field(ge=1)], ...], Field(min_length=1)] = (
        1,
    )
    order_seed: NonEmptyString | None = Field(
        default=None, description="Deterministic ordering seed; defaults to protocol."
    )
    inputs: tuple[NonEmptyString, ...] = Field(
        default=(),
        description="Additional files, relative to the config, frozen by byte hash without interpreting their contents.",
    )


class ExperimentClip(SchemaModel):
    dataset: NonEmptyString
    root: NonEmptyString
    manifest_sha256: SHA256
    case: DatasetCase
    job: TranscriptionJob
    wav_sha256: SHA256
    prompts: Annotated[tuple[TrialPrompt, ...], Field(min_length=1)]
    scorer: Annotated[
        ChordScorerConfig | MelodyScorerConfig | NotesScorerConfig,
        Field(discriminator="scorer"),
    ]


class ExperimentPlan(VersionedModel):
    experiment_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    protocol: NonEmptyString
    stage: NonEmptyString
    order_seed: NonEmptyString
    execution: ExecutionKind
    code_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    code_sha256: SHA256
    environment: RunEnvironment
    inputs: tuple[FrozenFile, ...] = ()
    clips: Annotated[tuple[ExperimentClip, ...], Field(min_length=1)]
    routes: Annotated[tuple[ModelRoute, ...], Field(min_length=1)]
    repeats: Annotated[tuple[Annotated[int, Field(ge=1)], ...], Field(min_length=1)]


class ExperimentTrial(SchemaModel):
    id: SHA256
    sequence: int = Field(ge=1)
    experiment_id: NonEmptyString
    protocol: NonEmptyString
    stage: NonEmptyString
    dataset: NonEmptyString
    recording_id: NonEmptyString
    case_id: NonEmptyString
    model: NonEmptyString
    condition: NonEmptyString
    repeat: int = Field(ge=1)


class TrialRequest(SchemaModel):
    experiment_id: NonEmptyString | None = Field(default=None, exclude=True)
    trial_id: SHA256
    job: TranscriptionJob
    audio: bytes | None
    sandbox_audio: bytes | None = None
    prompt: NonEmptyString
    route: ModelRoute
    mode: TranscriptionMode = TranscriptionMode.DIRECT


class TranscriptionProgram(VersionedModel):
    model_config = ConfigDict(frozen=False, validate_assignment=True)

    mode: Literal[TranscriptionMode.AUTONOMOUS] = TranscriptionMode.AUTONOMOUS
    trial_id: SHA256
    job: TranscriptionJob
    route: ModelRoute
    dependencies: tuple[FrozenFile, ...]
    include_soundfile: bool = False
    cells: tuple[FrozenFile, ...] = ()
    observations: tuple[TranscriptionObservation, ...] = ()
    model_usage: tuple[ModelUsage, ...] = ()
    elapsed_s: float = Field(default=0, ge=0)
    sandbox_cpu_s: float | None = Field(default=None, ge=0)
    result: TranscriptionResult | None = None


class TrialResponse(SchemaModel):
    result: TranscriptionResult
    usage: ModelUsage
    model_response: ModelResponseMetadata | None = None


class ExperimentRegistration(VersionedModel):
    experiment_id: NonEmptyString
    execution: ExecutionKind
    plan_sha256: SHA256
    archive: NonEmptyString


class RegisteredDispatch(VersionedModel):
    archive: NonEmptyString
    intent_sha256: SHA256


class RequestIntent(VersionedModel):
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    trial_id: SHA256
    call_id: str = Field(pattern=r"^model-[1-9][0-9]*$")
    body_sha256: SHA256
    model: NonEmptyString
    provider: NonEmptyString
    direct: bool
    max_output_tokens: int = Field(ge=16)
    started_at: datetime


class ProviderReceipt(VersionedModel):
    http_status: int = Field(ge=100, le=599)
    generation_id: str | None = Field(default=None, max_length=200)


class SavedTranscriptionTurn(VersionedModel):
    intent_sha256: SHA256
    turn: TranscriptionTurn


class ExperimentQueue(VersionedModel):
    plans: Annotated[tuple[NonEmptyString, ...], Field(min_length=1)] = Field(
        description="Frozen experiment plan files, relative to the queue configuration; each experiment_id appears once."
    )


class QueueSnapshot(VersionedModel):
    config_sha256: SHA256
    plans: tuple[ExperimentPlan, ...]


class QueueReport(VersionedModel):
    stop_reason: ExperimentStop
    experiments: tuple[ExperimentReport, ...]


class SharedTrialEvent(SchemaModel):
    elapsed_s: float = Field(ge=0)
    kind: TraceEventKind
    call_id: str | None = None
    tool: AgentTool | None = None
    usage: ModelUsage | None = None
    exit_code: int | None = None
    prediction: Prediction | None = None


class SharedTrialTrace(VersionedModel):
    trial_id: str
    attempt_id: str
    model: str
    job: TranscriptionJob
    events: tuple[SharedTrialEvent, ...]
    result: TranscriptionResult | None


class TrialGrade(SchemaModel):
    prediction_sha256: SHA256
    metrics: dict[str, dict[str, float]]


class TrialAttempt(SchemaModel):
    resources: InferenceResources | None = None
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    archive: NonEmptyString
    status: TrialStatus
    latency_s: float = Field(ge=0)
    model_requests: int = Field(ge=0)
    reported_cost_usd: float = Field(ge=0)
    cost_usd: float | None = Field(ge=0)
    missing_cost_requests: tuple[str, ...]
    grade: TrialGrade | None = None
    score_error: str | None = None
    recovered: bool = False
    route_changed: bool = False


class TrialReport(SchemaModel):
    retry_count: int = Field(default=0, ge=0)
    trial: ExperimentTrial
    attempts: tuple[TrialAttempt, ...]


class ExperimentReport(VersionedModel):
    experiment_id: NonEmptyString
    plan_sha256: SHA256
    stop_reason: ExperimentStop
    dispatched: int = Field(ge=0)
    complete: int = Field(ge=0)
    scored: int = Field(ge=0)
    known_model_cost_usd: float = Field(ge=0)
    pending: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    unresolved: int = Field(default=0, ge=0)
    recovered: int = Field(default=0, ge=0)
    elapsed_s: float = Field(default=0, ge=0)
    estimated_remaining_s: float | None = Field(default=None, ge=0)
    eta_sample_count: int = Field(default=0, ge=0)
    trials: tuple[TrialReport, ...]


class RecordingPrompts(SchemaModel):
    recording: NonEmptyString
    wav_sha256: SHA256
    prompts: dict[str, NonEmptyString]


class PilotSelection(SchemaModel):
    model_config = ConfigDict(extra="ignore")
    recording: NonEmptyString
    split: NonEmptyString


class InferenceBudget(SchemaModel):
    level: InferenceBudgetLevel
    output_tokens: int = Field(ge=16)
    wall_time_s: float = Field(gt=0, le=300)
    turns: int = Field(ge=1)


class DirectRevision(SchemaModel):
    final: bool
    prediction: Prediction


class DirectObservation(SchemaModel):
    response: str
    feedback: str


class InferenceCall(SchemaModel):
    call_id: NonEmptyString
    usage: ModelUsage | None
    response: ModelResponseMetadata | None
    latency_s: float | None = Field(default=None, ge=0)


class InferenceResources(VersionedModel):
    mode: TranscriptionMode
    route: ModelRoute
    elapsed_s: float = Field(ge=0)
    elapsed_complete: bool
    interrupted: bool
    calls: tuple[InferenceCall, ...]
    usage: ModelUsage
    reported_cost_usd: float = Field(ge=0)
    model_requests: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    unanswered_requests: int = Field(ge=0)
    transport_retries: int = Field(default=0, ge=0, le=0)
    sandbox_cpu_s: float | None = Field(default=None, ge=0)
    sandbox_cpu_unavailable: bool
    sandbox_cpu_limit: float | None = Field(default=None, gt=0)
    sandbox_memory_mib: int | None = Field(default=None, gt=0)
    unused_output_tokens: int | None = Field(default=None, ge=0)
    unused_turns: int = Field(ge=0)
    output_truncated: bool | None
    reached_limits: tuple[InferenceLimit, ...]


class PilotExclusion(SchemaModel):
    recording_id: str
    reason: str


class PilotOutput(SchemaModel):
    id: SHA256
    recording_id: str
    case_id: str
    task: TranscriptionTask
    system: PilotSystem
    mode: TranscriptionMode | None = None
    budget: InferenceBudgetLevel | None = None


class PreparedPilot(VersionedModel):
    selection_seed: str
    source_archives: tuple[FrozenFile, ...]
    history_manifests: tuple[FrozenFile, ...]
    selected_recordings: tuple[str, ...]
    selected_groups: tuple[str, ...]
    historical_groups: tuple[str, ...]
    reserve_candidate_groups: tuple[str, ...]
    exclusions: tuple[PilotExclusion, ...]
    manifests: dict[TranscriptionTask, FrozenFile]
    outputs: tuple[PilotOutput, ...]
    annotation_manually_reviewed: bool = False
    dispatched: int = Field(default=0, ge=0, le=0)
