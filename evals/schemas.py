from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from evals.enums import DatasetSplit, ReferenceExclusion
from runner.enums import TranscriptionTask
from runner.schemas import SchemaModel, TimedEvent, VersionedModel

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
