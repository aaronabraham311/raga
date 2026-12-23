from collections.abc import Sequence

import numpy as np
from scipy.optimize import linear_sum_assignment

from evals.parsers import parse_reference
from evals.schemas import NoteReferenceEvent, NotesReference, UnscoredSpan
from evals.scorers.common import detection_metrics
from evals.scorers.schemas import NoteAssignment, NoteMatch, NotesScore
from runner.enums import TranscriptionTask
from runner.parsers import parse_prediction
from runner.schemas import NoteEvent, NotesPrediction, TranscriptionJob

SCORER_VERSION = "raga-notes-v1"
ONSET_TOLERANCE_S = 0.05
PITCH_TOLERANCE_CENTS = 50.0
OFFSET_RATIO = 0.2
OFFSET_MIN_TOLERANCE_S = 0.05


def _masked(onset: float, masks: Sequence[UnscoredSpan]) -> bool:
    return any(mask.start <= onset < mask.end for mask in masks)


def _observable_offset(
    note: NoteReferenceEvent, masks: Sequence[UnscoredSpan], duration_s: float
) -> bool:
    if note.offset_censored:
        return False
    region_end = min(
        (mask.start for mask in masks if mask.start > note.start),
        default=duration_s,
    )
    return note.end <= region_end


def _hits(
    refs: Sequence[NoteReferenceEvent], preds: Sequence[NoteEvent], *, offsets: bool
) -> np.ndarray:
    starts = np.around(
        np.abs(np.subtract.outer([n.start for n in refs], [n.start for n in preds])),
        decimals=4,
    )
    ref_hz = 440.0 * np.exp2((np.array([n.midi for n in refs]) - 69.0) / 12.0)
    pred_hz = 440.0 * np.exp2((np.array([n.midi for n in preds]) - 69.0) / 12.0)
    cents = 1200 * np.abs(np.subtract.outer(np.log2(ref_hz), np.log2(pred_hz)))
    hits = (starts <= ONSET_TOLERANCE_S) & (cents <= PITCH_TOLERANCE_CENTS)
    if offsets:
        ends = np.around(
            np.abs(np.subtract.outer([n.end for n in refs], [n.end for n in preds])),
            decimals=4,
        )
        tolerance = np.maximum(
            OFFSET_MIN_TOLERANCE_S,
            OFFSET_RATIO * np.array([n.end - n.start for n in refs]),
        )
        hits &= ends <= tolerance[:, None]
    return hits


def _assign(
    reference: NotesReference,
    prediction: Sequence[NoteEvent],
    duration_s: float,
    *,
    offsets: bool,
) -> NoteAssignment:
    scored = []
    censored = []
    for index, note in enumerate(reference.events):
        if note.onset_censored:
            censored.append(index)
        elif not _masked(note.start, reference.unscored):
            if offsets and not _observable_offset(note, reference.unscored, duration_s):
                censored.append(index)
            else:
                scored.append(index)
    ignored = tuple(
        i
        for i, note in enumerate(prediction)
        if _masked(note.start, reference.unscored)
    )
    candidates = tuple(i for i in range(len(prediction)) if i not in ignored)
    rows = (*scored, *censored)
    matches = []
    explained = []
    if rows and candidates:
        refs = [reference.events[index] for index in rows]
        preds = [prediction[index] for index in candidates]
        hits = _hits(refs, preds, offsets=False)
        if offsets and scored:
            hits[: len(scored)] = _hits(refs[: len(scored)], preds, offsets=True)
        weights = np.zeros((len(rows), len(candidates) + len(rows)), dtype=np.int64)
        weights[:, : len(candidates)] = hits
        weights[: len(scored), : len(candidates)] *= len(candidates) + 1
        assigned_rows, columns = linear_sum_assignment(weights, maximize=True)
        for row, column in zip(assigned_rows, columns, strict=True):
            if column >= len(candidates) or not hits[row, column]:
                continue
            match = NoteMatch(
                reference_index=rows[row], prediction_index=candidates[column]
            )
            (matches if row < len(scored) else explained).append(match)
    return NoteAssignment(
        matches=tuple(matches),
        explained=tuple(explained),
        ignored_prediction_indices=ignored,
        scored_reference_indices=tuple(scored),
        censored_reference_indices=tuple(censored),
    )


def _metrics(
    prefix: str, assignment: NoteAssignment, raw_count: int
) -> dict[str, float]:
    masked = len(assignment.ignored_prediction_indices)
    explained = len(assignment.explained)
    metrics = detection_metrics(
        prefix,
        len(assignment.matches),
        len(assignment.scored_reference_indices),
        raw_count - masked - explained,
    )
    metrics.update(
        {
            f"{prefix}_raw_prediction_count": float(raw_count),
            f"{prefix}_masked_prediction_count": float(masked),
            f"{prefix}_candidate_prediction_count": float(raw_count - masked),
            f"{prefix}_boundary_explained_count": float(explained),
            f"{prefix}_censored_reference_count": float(
                len(assignment.censored_reference_indices)
            ),
        }
    )
    return metrics


def score_notes(
    reference: NotesReference, prediction: Sequence[NoteEvent], duration_s: float
) -> NotesScore:
    job = TranscriptionJob(
        v=1, id="score-notes", task=TranscriptionTask.NOTES, duration_s=duration_s
    )
    parsed_reference = parse_reference(job, reference.model_dump_json())
    normalized = parse_prediction(
        job,
        NotesPrediction(
            v=1, task=TranscriptionTask.NOTES, events=tuple(prediction)
        ).model_dump_json(),
    )
    if not isinstance(parsed_reference, NotesReference) or not isinstance(
        normalized, NotesPrediction
    ):
        raise ValueError("polyphonic note inputs required")
    primary = _assign(parsed_reference, normalized.events, duration_s, offsets=False)
    secondary = _assign(parsed_reference, normalized.events, duration_s, offsets=True)
    return NotesScore(
        metrics={
            **_metrics("note", primary, len(normalized.events)),
            **_metrics("note_with_offset", secondary, len(normalized.events)),
        },
        primary=primary,
        secondary=secondary,
    )
