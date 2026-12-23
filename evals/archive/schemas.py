from pydantic import AwareDatetime, Field

from evals.archive.enums import EvidenceKind
from evals.schemas import SHA256
from runner.schemas import SchemaModel, VersionedModel


class EvidenceFile(SchemaModel):
    path: str = Field(min_length=1)
    sha256: SHA256
    size: int = Field(ge=0)


class ArchivedExperiment(SchemaModel):
    prefix: str = Field(min_length=1)
    kind: EvidenceKind


class EvidenceManifest(VersionedModel):
    captured_at: AwareDatetime
    experiments: tuple[ArchivedExperiment, ...] = Field(min_length=1)
    files: tuple[EvidenceFile, ...] = Field(min_length=1)


class ArchiveImport(SchemaModel):
    snapshot_id: SHA256
    files: int = Field(ge=0)
    experiments: int = Field(ge=0)


class RebuildReport(SchemaModel):
    snapshots: int = Field(ge=0)
    experiments: int = Field(ge=0)
    trials: int = Field(ge=0)
    attempts: int = Field(ge=0)
    scored_attempts: int = Field(ge=0)
    score_values: int = Field(ge=0)
    mocks: int = Field(ge=0)


class ExportManifest(VersionedModel):
    schema_version: str
    snapshot_ids: tuple[SHA256, ...]
    rows: int = Field(ge=0)
    sha256: SHA256


class ProgramRestore(SchemaModel):
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    files: int = Field(ge=1)
    program_sha256: SHA256
