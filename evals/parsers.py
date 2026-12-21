import json
import math
from itertools import pairwise

from pydantic import TypeAdapter

from evals.enums import ReferenceExclusion
from evals.schemas import (
    ChordReference,
    DatasetManifest,
    Reference,
    ReferenceChord,
    UnscoredSpan,
)
from runner.enums import TranscriptionTask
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


def parse_guitarset_reference(
    raw_json: bytes,
    recording_id: str,
    source_duration: float,
    crop_start: float,
    crop_duration: float,
) -> ChordReference:
    jams = json.loads(raw_json)
    metadata = jams["file_metadata"]
    if metadata["title"] != recording_id:
        raise ValueError("JAMS title does not match microphone recording")
    if not math.isclose(
        metadata["duration"], source_duration, rel_tol=0, abs_tol=0.001
    ):
        raise ValueError("JAMS duration does not match microphone recording")
    tracks = [a for a in jams["annotations"] if a["namespace"] == "chord"]
    if len(tracks) != 2:
        raise ValueError("expected instructed and performed GuitarSet chord tracks")

    # GuitarSet release order: lead sheet followed by inferred performance.
    # Preserve Harte/JAMS chord notation, including extensions and inversions.
    events: list[ReferenceChord] = []
    unscored: list[UnscoredSpan] = []
    cursor = 0.0
    previous_end = 0.0
    for item in tracks[1]["data"]:
        start = float(item["time"])
        end = start + float(item["duration"])
        label = item["value"]
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError("invalid GuitarSet chord interval")
        if math.isclose(start, previous_end, rel_tol=0, abs_tol=1e-9):
            start = previous_end
        if start < previous_end or end > source_duration + 0.001:
            raise ValueError("GuitarSet chord intervals overlap or exceed recording")
        previous_end = end
        if not isinstance(label, str) or not label.strip():
            raise ValueError("invalid GuitarSet chord label")
        left = min(crop_duration, max(0.0, start - crop_start))
        right = min(crop_duration, max(0.0, end - crop_start))
        if right <= left:
            continue
        if left > cursor:
            unscored.append(
                UnscoredSpan(start=cursor, end=left, reason=ReferenceExclusion.UNKNOWN)
            )
        if label == "X":
            unscored.append(
                UnscoredSpan(start=left, end=right, reason=ReferenceExclusion.UNKNOWN)
            )
        else:
            events.append(ReferenceChord(start=left, end=right, chord=label))
        cursor = right
    if cursor < crop_duration:
        unscored.append(
            UnscoredSpan(
                start=cursor, end=crop_duration, reason=ReferenceExclusion.UNKNOWN
            )
        )
    if not events:
        raise ValueError("GuitarSet crop has no scored chord labels")
    return ChordReference(
        v=1,
        task=TranscriptionTask.CHORDS,
        events=tuple(events),
        unscored=tuple(unscored),
    )
