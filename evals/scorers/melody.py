from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from mir_eval.transcription import average_overlap_ratio
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import maximum_bipartite_matching

from evals.enums import ReferenceExclusion
from evals.schemas import MelodyReference, ReferenceNote, UnscoredSpan
from evals.scorers.common import (
    TIME_EPSILON_S,
    aligned_spans,
    detection_metrics,
    error_metrics,
)
from runner.schemas import MelodyEvent

SCORER_VERSION = "1"
ONSET_TOLERANCE_S = 0.05
RELAXED_ONSET_TOLERANCE_S = 0.1
PITCH_TOLERANCE_SEMITONES = 0.5
OFFSET_RATIO = 0.2
OFFSET_MIN_TOLERANCE_S = 0.05


@dataclass(frozen=True)
class MelodyScore:
    metrics: dict[str, float]
    missed_notes: tuple[ReferenceNote, ...]
    extra_notes: tuple[ReferenceNote, ...]


def _merge_masks(masks: Sequence[UnscoredSpan]) -> tuple[UnscoredSpan, ...]:
    merged: list[UnscoredSpan] = []
    for mask in sorted(masks, key=lambda span: span.start):
        if merged and mask.start <= merged[-1].end:
            previous = merged.pop()
            start, end = previous.start, max(previous.end, mask.end)
            merged.append(
                UnscoredSpan(start=start, end=end, reason=ReferenceExclusion.EXCLUDED)
            )
        else:
            merged.append(mask)
    return tuple(merged)


def _scored_regions(
    masks: Sequence[UnscoredSpan], duration_s: float
) -> list[tuple[float, float]]:
    regions = []
    cursor = 0.0
    for mask in masks:
        if mask.end > duration_s:
            raise ValueError("melody mask exceeds clip duration")
        if cursor < mask.start:
            regions.append((cursor, mask.start))
        cursor = mask.end
    if cursor < duration_s:
        regions.append((cursor, duration_s))
    return regions


def _notes_in_region(
    events: Sequence[ReferenceNote | MelodyEvent], start: float, end: float
) -> list[ReferenceNote]:
    # A note that starts in unknown time does not become a new onset when the
    # mask ends. Clip offsets to the region edge; duration scoring covers all
    # labeled portions of sustained notes independently.
    return [
        ReferenceNote(start=note.start, end=min(note.end, end), midi=note.midi)
        for note in events
        if start <= note.start < end
    ]


def _pairs(eligible: np.ndarray) -> list[tuple[int, int]]:
    if not eligible.size:
        return []
    # Work directly in fractional MIDI and seconds for inclusive thresholds;
    # matching cardinality follows mir_eval without its timestamp rounding.
    matching = maximum_bipartite_matching(csr_matrix(eligible), perm_type="column")
    return [(index, int(other)) for index, other in enumerate(matching) if other >= 0]


def _intervals(notes: Sequence[ReferenceNote]) -> np.ndarray:
    return np.array([(note.start, note.end) for note in notes], dtype=float).reshape(
        (-1, 2)
    )


def score_melody(
    reference: MelodyReference,
    prediction: Sequence[MelodyEvent | ReferenceNote],
    duration_s: float,
    *,
    prediction_masks: Sequence[UnscoredSpan] = (),
) -> MelodyScore:
    if duration_s <= 0:
        raise ValueError("invalid melody clip duration")
    masks = _merge_masks((*reference.unscored, *prediction_masks))
    regions = _scored_regions(masks, duration_s)
    labeled = sum(end - start for start, end in regions)
    ref_seconds = pred_seconds = correct_seconds = octave_seconds = 0.0
    false_alarm_seconds = missed_voicing_seconds = 0.0
    for span in aligned_spans(reference.events, prediction, masks, duration_s):
        ref, pred = span.reference, span.prediction
        if ref is not None:
            ref_seconds += span.duration
        if pred is not None:
            pred_seconds += span.duration
        if ref is None and pred is not None:
            false_alarm_seconds += span.duration
        if ref is not None and pred is None:
            missed_voicing_seconds += span.duration
        if ref is not None and pred is not None:
            difference = abs(ref.midi - pred.midi)
            if difference <= PITCH_TOLERANCE_SEMITONES + TIME_EPSILON_S:
                correct_seconds += span.duration
            elif (
                abs(difference - 12 * round(difference / 12))
                <= PITCH_TOLERANCE_SEMITONES + TIME_EPSILON_S
            ):
                octave_seconds += span.duration
    metrics = {
        "labeled_seconds": labeled,
        "unscored_seconds": duration_s - labeled,
        "labeled_coverage": labeled / duration_s,
        "reference_voiced_seconds": ref_seconds,
        "prediction_voiced_seconds": pred_seconds,
        "correct_pitch_seconds": correct_seconds,
        "octave_error_seconds": octave_seconds,
        "false_alarm_seconds": false_alarm_seconds,
        "missed_voicing_seconds": missed_voicing_seconds,
    }
    if pred_seconds or ref_seconds:
        metrics["duration_pitch_precision"] = (
            correct_seconds / pred_seconds if pred_seconds else 0.0
        )
        metrics["duration_pitch_recall"] = (
            correct_seconds / ref_seconds if ref_seconds else 0.0
        )
        metrics["duration_pitch_f1"] = (
            2 * correct_seconds / (ref_seconds + pred_seconds)
        )
    prefix_counts = {
        name: 0 for name in ("note", "note_with_offset", "note_100ms", "onset")
    }
    reference_count = prediction_count = 0
    missed_notes: list[ReferenceNote] = []
    extra_notes: list[ReferenceNote] = []
    onset_errors: list[float] = []
    offset_errors: list[float] = []
    overlap_sum = 0.0
    for start, end in regions:
        refs = _notes_in_region(reference.events, start, end)
        preds = _notes_in_region(prediction, start, end)
        reference_count += len(refs)
        prediction_count += len(preds)
        ref_intervals, pred_intervals = _intervals(refs), _intervals(preds)
        onsets = abs(np.subtract.outer(ref_intervals[:, 0], pred_intervals[:, 0]))
        offsets = abs(np.subtract.outer(ref_intervals[:, 1], pred_intervals[:, 1]))
        pitch_errors = abs(
            np.subtract.outer(
                [note.midi for note in refs], [note.midi for note in preds]
            )
        )
        pitch_hits = pitch_errors <= PITCH_TOLERANCE_SEMITONES + TIME_EPSILON_S
        onset_hits = onsets <= ONSET_TOLERANCE_S + TIME_EPSILON_S
        offset_tolerance = np.maximum(
            OFFSET_MIN_TOLERANCE_S,
            OFFSET_RATIO * (ref_intervals[:, 1] - ref_intervals[:, 0]),
        )
        matching = {
            "note": _pairs(onset_hits & pitch_hits),
            "note_with_offset": _pairs(
                onset_hits
                & pitch_hits
                & (offsets <= offset_tolerance[:, None] + TIME_EPSILON_S)
            ),
            "note_100ms": _pairs(
                (onsets <= RELAXED_ONSET_TOLERANCE_S + TIME_EPSILON_S) & pitch_hits
            ),
            "onset": _pairs(onset_hits),
        }
        for name, pairs in matching.items():
            prefix_counts[name] += len(pairs)
        notes = matching["note"]
        matched_refs = {i for i, _ in notes}
        matched_preds = {j for _, j in notes}
        missed_notes.extend(
            note for i, note in enumerate(refs) if i not in matched_refs
        )
        extra_notes.extend(
            note for j, note in enumerate(preds) if j not in matched_preds
        )
        onset_errors.extend(preds[j].start - refs[i].start for i, j in notes)
        offset_errors.extend(preds[j].end - refs[i].end for i, j in notes)
        if notes:
            overlap_sum += len(notes) * average_overlap_ratio(
                ref_intervals, pred_intervals, notes
            )
    for name, matched in prefix_counts.items():
        metrics.update(
            detection_metrics(name, matched, reference_count, prediction_count)
        )
    metrics.update(error_metrics("note_onset", onset_errors))
    metrics.update(error_metrics("note_offset", offset_errors))
    if prefix_counts["note"]:
        metrics["note_average_overlap_ratio"] = overlap_sum / prefix_counts["note"]
    return MelodyScore(metrics, tuple(missed_notes), tuple(extra_notes))
