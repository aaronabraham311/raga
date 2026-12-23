import csv
import json
import math
import re
from itertools import pairwise

from pydantic import TypeAdapter

from evals.enums import ReferenceExclusion
from evals.schemas import (
    AAMFullInventory,
    BatchPlan,
    ChordReference,
    DatasetManifest,
    DirectRevision,
    ExperimentConfig,
    ExperimentPlan,
    MelodyReference,
    NoteReferenceEvent,
    NotesReference,
    RecordingPrompts,
    Reference,
    ReferenceChord,
    ReferenceNote,
    UnscoredSpan,
)
from runner.enums import TranscriptionTask
from runner.parsers import parse_transcription_turn
from runner.schemas import (
    ModelResponseMetadata,
    ModelUsage,
    TranscriptionJob,
    TranscriptionTurn,
)

_reference_adapter = TypeAdapter[Reference](Reference)


def parse_saved_response(
    raw: bytes, *, direct: bool, generation_id: str | None = None
) -> TranscriptionTurn:
    try:
        turn = parse_transcription_turn(raw, direct=direct)
        if (
            generation_id is not None
            and turn.model_response is not None
            and turn.model_response.generation_id is None
        ):
            turn = turn.model_copy(
                update={
                    "model_response": turn.model_response.model_copy(
                        update={"generation_id": generation_id}
                    )
                }
            )
        return turn
    except ValueError, TypeError, KeyError, AttributeError:
        pass
    try:
        document = json.loads(raw)
    except ValueError, UnicodeError:
        document = {}
    if not isinstance(document, dict):
        document = {}
    usage = document.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    try:
        billing = ModelUsage(cost_usd=usage.get("cost"))
    except ValueError:
        billing = ModelUsage()
    model = document.get("model")
    generation = document.get("id")
    return TranscriptionTurn(
        usage=billing,
        model_response=ModelResponseMetadata(
            model=model if isinstance(model, str) and len(model) <= 200 else None,
            generation_id=generation
            if isinstance(generation, str) and len(generation) <= 200
            else generation_id,
        ),
        error="invalid provider response; original evidence retained",
    )


def parse_batch_plan(raw_json: str | bytes) -> BatchPlan:
    return BatchPlan.model_validate_json(raw_json, strict=True)


def parse_experiment_plan(raw_json: str | bytes) -> ExperimentPlan:
    return ExperimentPlan.model_validate_json(raw_json, strict=True)


def parse_experiment_config(raw_json: str | bytes) -> ExperimentConfig:
    return ExperimentConfig.model_validate_json(raw_json, strict=True)


def parse_recording_prompts(raw_json: str | bytes) -> dict[str, RecordingPrompts]:
    return TypeAdapter(dict[str, RecordingPrompts]).validate_json(raw_json, strict=True)


def parse_manifest(raw_json: str | bytes) -> DatasetManifest:
    return DatasetManifest.model_validate_json(raw_json, strict=True)


def parse_aam_full_inventory(raw_json: bytes) -> AAMFullInventory:
    inventory = AAMFullInventory.model_validate_json(raw_json, strict=True)
    if (
        inventory.release != "v1.1.0"
        or inventory.source != "https://doi.org/10.5281/zenodo.5794629"
    ):
        raise ValueError("inventory is for a different AAM release")
    ids = {track.track_id for track in inventory.verified}
    if (
        inventory.failed
        or inventory.pending
        or len(ids) != len(inventory.verified)
        or len(ids) != len(inventory.selected)
        or ids != set(inventory.selected)
    ):
        raise ValueError(
            "AAM inventory must contain one verified entry per selected track"
        )
    return inventory


def parse_reference(job: TranscriptionJob, raw_json: str | bytes) -> Reference:
    reference = _reference_adapter.validate_json(raw_json, strict=True)
    if reference.task != job.task:
        raise ValueError("reference task does not match job task")
    if isinstance(reference, NotesReference):
        return _validate_notes_reference(job, reference)
    # Masks may overlap labeled events; they take precedence during scoring.
    for timeline in (reference.events, reference.unscored):
        if any(left.end > right.start for left, right in pairwise(timeline)):
            raise ValueError("reference spans overlap or are out of order")
        if timeline and timeline[-1].end > job.duration_s:
            raise ValueError("reference span exceeds clip duration")
    return reference


def _validate_notes_reference(
    job: TranscriptionJob, reference: NotesReference
) -> NotesReference:
    identities = set()
    for event in reference.events:
        if (event.track, event.source_index) in identities:
            raise ValueError("duplicate source note identity")
        identities.add((event.track, event.source_index))
        start = event.source_start - reference.crop_start_s
        end = event.source_end - reference.crop_start_s
        if not (
            event.source_end > event.source_start
            and end > 0
            and start < job.duration_s
            and event.end <= job.duration_s
            and math.isclose(event.start, max(0.0, start), rel_tol=0, abs_tol=1e-9)
            and math.isclose(
                event.end, min(job.duration_s, end), rel_tol=0, abs_tol=1e-9
            )
            and event.onset_censored == (start < 0)
            and event.offset_censored == (end > job.duration_s)
        ):
            raise ValueError(
                "note reference interval or boundary flags differ from source"
            )
    if any(mask.end > job.duration_s for mask in reference.unscored):
        raise ValueError("reference mask exceeds clip duration")
    return reference.model_copy(
        update={
            "events": tuple(
                sorted(
                    reference.events, key=lambda note: (note.start, note.midi, note.end)
                )
            ),
            "unscored": tuple(sorted(reference.unscored, key=lambda mask: mask.start)),
        }
    )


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


def parse_guitarset_notes(
    raw_json: bytes,
    recording_id: str,
    source_duration: float,
    crop_start: float,
    crop_duration: float,
) -> NotesReference:
    if not (
        all(
            math.isfinite(value)
            for value in (source_duration, crop_start, crop_duration)
        )
        and source_duration > 0
        and crop_start >= 0
        and crop_duration > 0
        and crop_start + crop_duration <= source_duration
    ):
        raise ValueError("invalid note source or crop duration")
    jams = json.loads(raw_json)
    metadata = jams["file_metadata"]
    if metadata["title"] != recording_id:
        raise ValueError("JAMS title does not match microphone recording")
    if not math.isclose(
        metadata["duration"], source_duration, rel_tol=0, abs_tol=0.001
    ):
        raise ValueError("JAMS duration does not match microphone recording")
    tracks = [a for a in jams["annotations"] if a["namespace"] == "note_midi"]
    if len(tracks) != 6:
        raise ValueError("expected six GuitarSet note_midi tracks")
    events = []
    for track_index, track in enumerate(tracks):
        for source_index, item in enumerate(track["data"]):
            start = float(item["time"])
            end = start + float(item["duration"])
            pitch = float(item["value"])
            if not (
                math.isfinite(start)
                and math.isfinite(end)
                and math.isfinite(pitch)
                and 0 <= pitch <= 127
                and 0 <= start < end <= source_duration + 0.001
            ):
                raise ValueError("invalid GuitarSet note source interval")
            if end <= crop_start or start >= crop_start + crop_duration:
                continue
            events.append(
                NoteReferenceEvent(
                    start=max(0.0, start - crop_start),
                    end=min(crop_duration, end - crop_start),
                    midi=pitch,
                    source_start=start,
                    source_end=end,
                    track=track_index,
                    source_index=source_index,
                    onset_censored=start < crop_start,
                    offset_censored=end > crop_start + crop_duration,
                )
            )
    reference = NotesReference(
        v=1, task=TranscriptionTask.NOTES, crop_start_s=crop_start, events=tuple(events)
    )
    return _validate_notes_reference(
        TranscriptionJob(
            v=1,
            id="guitarset-notes",
            task=TranscriptionTask.NOTES,
            duration_s=crop_duration,
        ),
        reference,
    )


def _aam_rows(
    raw: bytes, relation: str, attributes: tuple[str, ...]
) -> list[list[str]]:
    lines = [
        line.strip()
        for line in raw.decode("utf-8-sig").splitlines()
        if line.strip() and not line.lstrip().startswith("%")
    ]
    header = [f"@RELATION '{relation}'", *attributes]
    if lines[: len(header)] != header:
        raise ValueError("AAM relation or annotation columns do not match the track")
    data = lines[len(header) :]
    # The published beatinfo files omit the @DATA marker.
    if data and data[0] == "@DATA":
        data = data[1:]
    rows = list(csv.reader(data, quotechar="'", strict=True))
    if not rows or any(len(row) != len(attributes) for row in rows):
        raise ValueError("invalid AAM annotation rows")
    times = [float(row[0]) for row in rows]
    if (
        times[0] != 0
        or not all(math.isfinite(time) for time in times)
        or any(left >= right for left, right in pairwise(times))
    ):
        raise ValueError("AAM annotation times must increase from zero")
    return rows


def parse_aam_reference(
    raw_beats: bytes,
    raw_segments: bytes,
    recording_id: str,
    source_duration: float,
    crop_start: float,
    crop_duration: float,
) -> ChordReference:
    beats = _aam_rows(
        raw_beats,
        f"Beat information of {recording_id}",
        (
            "@ATTRIBUTE 'Start time in seconds' NUMERIC",
            "@ATTRIBUTE 'Bar count' NUMERIC",
            "@ATTRIBUTE 'Quarter count' NUMERIC",
            "@ATTRIBUTE 'Chord name' STRING",
        ),
    )
    segments = _aam_rows(
        raw_segments,
        f"Segment information of {recording_id}",
        (
            "@ATTRIBUTE 'Start time in seconds' NUMERIC",
            "@ATTRIBUTE 'Mark' STRING",
            "@ATTRIBUTE 'Tempo' NUMERIC",
            "@ATTRIBUTE 'Key' STRING",
            "@ATTRIBUTE 'Instruments' STRING",
            "@ATTRIBUTE 'Generator' STRING",
        ),
    )
    if len(segments) < 2 or segments[-1][1:3] != ["end", "0"]:
        raise ValueError("AAM segment annotation is missing its terminal end marker")
    annotated_end = float(segments[-1][0])
    # Tiny AAM v1.1.0 mixes have approximately 2.721 s of audio past the
    # segment end marker (verified on all 20 released mixes).
    if not math.isclose(
        source_duration - annotated_end, 2.721, rel_tol=0, abs_tol=0.05
    ):
        raise ValueError("AAM annotation duration does not match the mix")

    # Check the quarter-note grid against the annotated segment tempo and endpoint.
    # Times in the release are rounded decimal seconds.
    beat_index = 0
    times = [float(row[0]) for row in beats]
    for segment, following in pairwise(segments):
        start, end = float(segment[0]), float(following[0])
        tempo = float(segment[2])
        if not math.isfinite(tempo) or tempo <= 0:
            raise ValueError("invalid AAM segment tempo")
        beat_duration = 60 / tempo
        count = round((end - start) / beat_duration)
        if (
            count <= 0
            or abs(start + count * beat_duration - end) > 0.01
            or beat_index + count > len(beats)
        ):
            raise ValueError("AAM beat and segment timing disagree")
        for offset in range(count):
            if (
                abs(times[beat_index + offset] - (start + offset * beat_duration))
                > 0.01
            ):
                raise ValueError("AAM beat and segment timing disagree")
        beat_index += count
    if beat_index != len(beats):
        raise ValueError("AAM beat and segment timing disagree")

    events: list[ReferenceChord] = []
    for index, row in enumerate(beats):
        label = row[3]
        if label == "N.C.":
            label = "N"
        else:
            match = re.fullmatch(r"([A-G][#b]?)(maj|min)", label)
            if match is None:
                raise ValueError(f"unsupported AAM chord label: {label}")
            label = f"{match[1]}:{match[2]}"
        start = max(0.0, times[index] - crop_start)
        end = min(
            crop_duration,
            (times[index + 1] if index + 1 < len(times) else annotated_end)
            - crop_start,
        )
        if end <= start:
            continue
        if events and events[-1].chord == label and events[-1].end == start:
            start = events.pop().start
        events.append(ReferenceChord(start=start, end=end, chord=label))
    if not events:
        raise ValueError("AAM crop has no scored chord labels")
    unscored = (
        (
            UnscoredSpan(
                start=events[-1].end,
                end=crop_duration,
                reason=ReferenceExclusion.UNKNOWN,
            ),
        )
        if events[-1].end < crop_duration
        else ()
    )
    return ChordReference(
        v=1, task=TranscriptionTask.CHORDS, events=tuple(events), unscored=unscored
    )


def parse_direct_revision(raw: str) -> DirectRevision:
    return DirectRevision.model_validate_json(raw, strict=True)
