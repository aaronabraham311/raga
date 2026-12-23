import json
import math
from itertools import pairwise

from mir_eval import chord

from evals.baselines.enums import BaselineKind
from evals.baselines.schemas import (
    BaselineSet,
    LabInterval,
    PredictionArchive,
    ReportGroups,
    SetupManifest,
    WorkerResponse,
)
from evals.scorers.chord_labels import prediction_label
from runner.enums import TranscriptionTask
from runner.parsers import parse_prediction
from runner.schemas import (
    ChordEvent,
    ChordPrediction,
    NotesPrediction,
    TranscriptionJob,
)


def parse_baselines(raw: str | bytes) -> BaselineSet:
    result = BaselineSet.model_validate_json(raw)
    names = [system.name for system in result.systems]
    if len(set(names)) != len(names):
        raise ValueError("duplicate baseline name")
    return result


def parse_report_groups(raw: str | bytes) -> ReportGroups:
    result = ReportGroups.model_validate_json(raw)
    keys = [(item.dataset, item.recording_id) for item in result.assignments]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate report group assignment")
    return result


def parse_setup_manifest(raw: str | bytes) -> SetupManifest:
    result = SetupManifest.model_validate_json(raw)
    for source in result.systems:
        if source.kind not in (
            BaselineKind.BTC,
            BaselineKind.CHORDFORMER,
            BaselineKind.BASIC_PITCH,
        ):
            raise ValueError("setup source must be a published specialist")
        for name in (
            source.directory,
            source.patch,
            source.requirements,
            *(item.path for item in source.checkpoints),
        ):
            if name.startswith("/") or ".." in name.split("/"):
                raise ValueError("setup asset path must be relative")
    return result


def parse_archive(raw: str | bytes) -> PredictionArchive:
    result = PredictionArchive.model_validate_json(raw)
    hashes = [item.audio_sha256 for item in result.predictions]
    if len(set(hashes)) != len(hashes):
        raise ValueError("duplicate archived audio identity")
    return result


def parse_worker_response(raw: bytes) -> WorkerResponse:
    result = WorkerResponse.model_validate_json(raw)
    if (
        sum(value is not None for value in (result.lab, result.notes, result.error))
        != 1
    ):
        raise ValueError("worker must return either labels, notes or an error")
    if result.notes is not None and (
        result.native_output is None or result.runtime is None
    ):
        raise ValueError("note worker must retain native activations and runtime")
    return result.model_copy(update={"raw_response": raw.decode()})


def parse_note_events(
    job: TranscriptionJob, response: WorkerResponse
) -> NotesPrediction:
    if job.task != TranscriptionTask.NOTES or response.notes is None:
        raise ValueError("note conversion requires a note task and native events")
    result = parse_prediction(
        job,
        json.dumps(
            {
                "v": 1,
                "task": TranscriptionTask.NOTES,
                "events": [
                    {"start": note.start, "end": note.end, "midi": note.midi}
                    for note in response.notes
                ],
            }
        ),
    )
    if not isinstance(result, NotesPrediction):
        raise ValueError("note baseline did not return notes")
    return result


def _lead_sheet(label: str) -> str:
    if label == "N":
        return label
    chord.validate_chord_label(label)
    root, quality, extensions, bass = chord.split(label)
    suffix = {"maj": "", "min": "m"}.get(quality, quality)
    if extensions:
        suffix += "(" + ",".join(sorted(extensions)) + ")"
    result = root + suffix
    if bass != "1":
        pitch = (
            chord.pitch_class_to_semitone(root) + chord.scale_degree_to_semitone(bass)
        ) % 12
        result += (
            "/"
            + ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")[pitch]
        )
    ChordEvent(start=0, end=1, chord=result)
    original = chord.encode(label, reduce_extended_chords=True)
    restored = chord.encode(prediction_label(result), reduce_extended_chords=True)
    if (
        original[0] != restored[0]
        or original[2] != restored[2]
        or not (original[1] == restored[1]).all()
    ):
        raise ValueError(f"unsupported specialist chord: {label}")
    return result


def lead_sheet(label: str) -> str:
    try:
        return _lead_sheet(label)
    except chord.InvalidChordException as exc:
        raise ValueError(f"unsupported specialist chord: {label}") from exc


def parse_lab(raw: str, duration_s: float, frame_s: float) -> ChordPrediction:
    if (
        not math.isfinite(duration_s)
        or duration_s <= 0
        or not math.isfinite(frame_s)
        or frame_s <= 0
    ):
        raise ValueError("invalid duration or feature frame")
    intervals = []
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) != 3:
            raise ValueError("invalid specialist label row")
        start, end, label = parts
        row = LabInterval(start=float(start), end=float(end), label=label)
        lead_sheet(row.label)
        if row.end <= row.start:
            raise ValueError("non-positive specialist interval")
        intervals.append(row)
    if not intervals or intervals[0].start != 0:
        raise ValueError("specialist output must begin at zero")
    for left, right in pairwise(intervals):
        if left.end != right.start:
            raise ValueError("specialist output overlaps or has a gap")
    if any(row.start >= duration_s for row in intervals):
        raise ValueError("specialist event starts outside the crop")
    if abs(intervals[-1].end - duration_s) > frame_s + 0.001:
        raise ValueError("specialist output does not end within one terminal frame")
    return ChordPrediction(
        v=1,
        task=TranscriptionTask.CHORDS,
        events=tuple(
            ChordEvent(
                start=row.start,
                end=duration_s if i == len(intervals) - 1 else row.end,
                chord=lead_sheet(row.label),
            )
            for i, row in enumerate(intervals)
        ),
    )
