from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from evals.enums import DatasetSplit, ReferenceExclusion
from runner.enums import AgentInputMode, RunEnvironment, TranscriptionTask
from runner.schemas import AgentLimits, SchemaModel, TimedEvent, VersionedModel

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


type Reference = Annotated[
    ChordReference | MelodyReference, Field(discriminator="task")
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
