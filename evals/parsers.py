import csv
import json
import math
from itertools import pairwise

from pydantic import TypeAdapter

from evals.enums import ReferenceExclusion
from evals.schemas import (
    ChordReference,
    DatasetManifest,
    MelodyReference,
    Reference,
    ReferenceChord,
    ReferenceNote,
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


def parse_vocadito_reference(
    raw_csv: bytes, source_duration: float, crop_start: float, crop_duration: float
) -> MelodyReference:
    # Official CSV columns are onset (s), pitch (Hz), and duration (s).
    # The release includes a one-frame overlap and a few tail overruns <10 ms.
    rows: list[ReferenceNote] = []
    for row in csv.reader(raw_csv.decode().splitlines()):
        if len(row) != 3:
            raise ValueError("invalid vocadito note row")
        start, pitch, duration = map(float, row)
        end = start + duration
        if not (
            all(math.isfinite(value) for value in (start, pitch, end))
            and 0 <= start < min(end, source_duration)
            and pitch > 0
            and end <= source_duration + 0.010
        ):
            raise ValueError("invalid vocadito note interval or pitch")
        if rows and start < rows[-1].end:
            previous = rows[-1]
            if start <= previous.start or previous.end - start > 1 / 44100 + 1e-9:
                raise ValueError("vocadito notes overlap or are out of order")
            # Keep annotated onsets and remove only the negligible overlap.
            rows[-1] = ReferenceNote(
                start=previous.start, end=start, midi=previous.midi
            )
        rows.append(
            ReferenceNote(
                start=start,
                end=min(end, source_duration),
                midi=69 + 12 * math.log2(pitch / 440),
            )
        )
    if not rows:
        raise ValueError("missing vocadito note annotations")
    events: list[ReferenceNote] = []
    for note in rows:
        left = max(0.0, note.start - crop_start)
        right = min(crop_duration, note.end - crop_start)
        if right > left:
            events.append(ReferenceNote(start=left, end=right, midi=note.midi))
    # Uncovered time is a rest, including crops consisting entirely of a pause.
    return MelodyReference(v=1, task=TranscriptionTask.MELODY, events=tuple(events))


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
