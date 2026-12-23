from enum import StrEnum


class ArtifactKind(StrEnum):
    SOURCE = "source"
    PART = "part"
    GUITAR = "guitar"
    PROVENANCE = "provenance"


class SongVersionOrigin(StrEnum):
    SAVED_IMPORT = "saved_import"
    GENERATED = "generated"


class SourceAssociation(StrEnum):
    OPERATOR_PAIRED = "operator_paired"
    PREPARED_RECORDING = "prepared_recording"


class BillingStatus(StrEnum):
    NOT_STARTED = "not_started"
    KNOWN = "known"
    UNKNOWN = "unknown"


class LedgerState(StrEnum):
    PENDING = "pending"
    SETTLED = "settled"
    UNKNOWN = "unknown"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
