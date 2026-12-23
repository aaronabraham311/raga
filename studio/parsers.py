from .schemas import (
    AttemptSummary,
    GenerationConfiguration,
    JobLedger,
    JobRequest,
    SongDeletionArtifacts,
    SongVersionProvenance,
    WorkerSettings,
)


def parse_song_deletion_artifacts(data: str) -> SongDeletionArtifacts:
    return SongDeletionArtifacts.model_validate_json(data)


def parse_configuration(data: bytes) -> GenerationConfiguration:
    return GenerationConfiguration.model_validate_json(data)


def parse_song_version_provenance(data: bytes) -> SongVersionProvenance:
    return SongVersionProvenance.model_validate_json(data)


def parse_job_request(data: str) -> JobRequest:
    return JobRequest.model_validate_json(data)


def parse_worker_settings(data: bytes) -> WorkerSettings:
    return WorkerSettings.model_validate_json(data)


def parse_job_ledger(data: bytes) -> JobLedger:
    return JobLedger.model_validate_json(data)


def parse_attempt_summary(data: bytes) -> AttemptSummary:
    return AttemptSummary.model_validate_json(data)
