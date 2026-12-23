from enum import StrEnum


class ArtifactKind(StrEnum):
    SOURCE = "source"
    PART = "part"
    GUITAR = "guitar"
    PROVENANCE = "provenance"


class SongVersionOrigin(StrEnum):
    SAVED_IMPORT = "saved_import"


class SourceAssociation(StrEnum):
    OPERATOR_PAIRED = "operator_paired"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
