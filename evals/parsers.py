from itertools import pairwise

from pydantic import TypeAdapter

from evals.schemas import DatasetManifest, Reference
from runner.schemas import TranscriptionJob

_reference_adapter = TypeAdapter[Reference](Reference)


def parse_manifest(raw_json: str | bytes) -> DatasetManifest:
    return DatasetManifest.model_validate_json(raw_json, strict=True)


def parse_reference(job: TranscriptionJob, raw_json: str | bytes) -> Reference:
    reference = _reference_adapter.validate_json(raw_json, strict=True)
    if reference.task != job.task:
        raise ValueError("reference task does not match job task")
    # Masks may overlap labeled events; they take precedence during scoring.
    for timeline in (reference.events, reference.unscored):
        if any(left.end > right.start for left, right in pairwise(timeline)):
            raise ValueError("reference spans overlap or are out of order")
        if timeline and timeline[-1].end > job.duration_s:
            raise ValueError("reference span exceeds clip duration")
    return reference
