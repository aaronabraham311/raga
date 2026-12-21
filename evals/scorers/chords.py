from dataclasses import dataclass
from itertools import pairwise
from typing import NamedTuple

import numpy as np
from mir_eval import chord

from evals.schemas import ChordReference
from evals.scorers.chord_labels import prediction_label, reference_label, triad_key
from evals.scorers.common import (
    TIME_EPSILON_S,
    aligned_spans,
    detection_metrics,
    error_metrics,
)
from runner.schemas import ChordPrediction

SCORER_VERSION = "1"
BOUNDARY_TOLERANCES_MS = (250, 100)


@dataclass(frozen=True)
class ChordError:
    start: float
    end: float
    reference: str
    prediction: str


@dataclass(frozen=True)
class ChordScore:
    metrics: dict[str, float]
    errors: tuple[ChordError, ...]


class BoundaryMatch(NamedTuple):
    count: int
    negative_error: float


def match_boundaries(
    reference_times: list[float], prediction_times: list[float], tolerance_s: float
) -> list[float]:
    # Both sequences are sorted. Maximize matches, then minimize total error.
    rows, columns = len(reference_times), len(prediction_times)
    values = [[BoundaryMatch(0, 0.0)] * (columns + 1) for _ in range(rows + 1)]
    steps = [[0] * (columns + 1) for _ in range(rows + 1)]
    for i, ref in enumerate(reference_times, 1):
        for j, pred in enumerate(prediction_times, 1):
            previous = values[i - 1][j]
            best, step = previous, 1
            if values[i][j - 1] > best:
                best, step = values[i][j - 1], 2
            error = abs(pred - ref)
            if error <= tolerance_s + TIME_EPSILON_S:
                count, neg_error = values[i - 1][j - 1]
                match = BoundaryMatch(count + 1, neg_error - error)
                if match >= best:
                    best, step = match, 3
            values[i][j], steps[i][j] = best, step
    errors = []
    i, j = rows, columns
    while i and j:
        step = steps[i][j]
        if step == 3:
            errors.append(prediction_times[j - 1] - reference_times[i - 1])
        if step in (1, 3):
            i -= 1
        if step in (2, 3):
            j -= 1
    return list(reversed(errors))


def _accuracy(
    metrics: dict[str, float], name: str, values: np.ndarray, durations: np.ndarray
) -> None:
    eligible = values >= 0
    scored = float(durations[eligible].sum())
    metrics[f"{name}_eligible_seconds"] = scored
    correct = float(np.dot(values[eligible], durations[eligible]))
    metrics[f"{name}_correct_seconds"] = correct
    if scored:
        metrics[name] = correct / scored


def _changes(intervals: list[tuple[float, float, str]]) -> list[float]:
    return [
        right[0]
        for left, right in pairwise(intervals)
        if triad_key(left[2]) != triad_key(right[2])
    ]


def _segments(start: float, end: float, changes: list[float]) -> np.ndarray:
    times = [start, *changes, end]
    return np.array(list(pairwise(times)))


def score_chords(
    reference: ChordReference,
    prediction: ChordPrediction,
    duration_s: float,
    *,
    rich_harmony: bool = True,
) -> ChordScore:
    if duration_s <= 0 or prediction.events[-1].end != duration_s:
        raise ValueError("invalid chord clip duration")
    # Unknown gaps and masks split the timeline into independent scored regions.
    groups: list[list[tuple[float, float, str, str]]] = []
    errors: list[ChordError] = []
    invalid_seconds = 0.0
    explicit_bass = []
    for span in aligned_spans(
        reference.events, prediction.events, reference.unscored, duration_s
    ):
        if span.reference is None or span.reference.chord == "X":
            continue
        assert span.prediction is not None
        ref = reference_label(span.reference.chord)
        pred = prediction_label(span.prediction.chord)
        if not groups or groups[-1][-1][1] != span.start:
            groups.append([])
        groups[-1].append((span.start, span.end, ref, pred))
        explicit_bass.append("/" in ref)
        if pred == "X":
            invalid_seconds += span.duration
        if triad_key(ref) != triad_key(pred):
            errors.append(
                ChordError(
                    span.start, span.end, span.reference.chord, span.prediction.chord
                )
            )
    items = [item for group in groups for item in group]
    durations = np.array([end - start for start, end, _, _ in items])
    labeled = float(durations.sum())
    metrics = {
        "labeled_seconds": labeled,
        "unscored_seconds": duration_s - labeled,
        "labeled_coverage": labeled / duration_s,
        "unsupported_prediction_seconds": invalid_seconds,
    }
    if not items:
        return ChordScore(metrics, ())
    refs = [item[2].split("/")[0] for item in items]
    preds = [item[3].split("/")[0] for item in items]
    valid_predictions = np.array([label != "X" for label in preds])
    # Inversion-independent comparisons use the chord before the slash. Invalid
    # predictions receive zero against every eligible label, including N.
    functions = {"root_accuracy": chord.root, "major_minor_accuracy": chord.majmin}
    if rich_harmony:
        functions.update(
            {
                "triad_accuracy": chord.triads,
                "seventh_accuracy": chord.sevenths,
                "tetrad_accuracy": chord.tetrads,
            }
        )
    for name, compare in functions.items():
        values = compare(refs, preds)
        values[(values >= 0) & ~valid_predictions] = 0
        _accuracy(metrics, name, values, durations)
    if rich_harmony:
        # The standard tetrad metric ignores upper extensions. This additional
        # comparison folds explicitly annotated extensions into pitch classes.
        ref_roots, ref_pitches, _ = chord.encode_many(refs, True)
        pred_roots, pred_pitches, _ = chord.encode_many(preds, True)
        extended = (ref_roots == pred_roots) & np.all(
            ref_pitches == pred_pitches, axis=1
        )
        _accuracy(
            metrics, "extended_chord_accuracy", extended & valid_predictions, durations
        )
    no_chord = np.array([label == "N" for label in refs])
    predicted_no_chord = np.array([label == "N" for label in preds])
    _accuracy(
        metrics,
        "no_chord_accuracy",
        np.where(no_chord, predicted_no_chord, -1),
        durations,
    )
    _accuracy(
        metrics,
        "chord_only_major_minor_accuracy",
        np.where(no_chord, -1, chord.majmin(refs, preds)),
        durations,
    )
    if rich_harmony and any(explicit_bass):
        original_refs, original_preds = (
            [item[2] for item in items],
            [item[3] for item in items],
        )
        ref_roots, _, ref_basses = chord.encode_many(original_refs)
        pred_roots, _, pred_basses = chord.encode_many(original_preds)
        known = np.array(explicit_bass)
        bass_equal = (
            (ref_roots + ref_basses) % 12 == (pred_roots + pred_basses) % 12
        ) & (pred_roots >= 0)
        _accuracy(
            metrics,
            "bass_accuracy",
            np.where(known, bass_equal & valid_predictions, -1),
            durations,
        )
        _accuracy(
            metrics,
            "inversion_accuracy",
            np.where(
                known, bass_equal & (ref_roots == pred_roots) & valid_predictions, -1
            ),
            durations,
        )
    boundary_counts = [0, 0]
    matches: dict[int, list[float]] = {ms: [] for ms in BOUNDARY_TOLERANCES_MS}
    overseg, underseg = 0.0, 0.0
    for group in groups:
        start, end = group[0][0], group[-1][1]
        ref_changes = _changes([(a, b, ref) for a, b, ref, _ in group])
        pred_changes = _changes([(a, b, pred) for a, b, _, pred in group])
        boundary_counts[0] += len(ref_changes)
        boundary_counts[1] += len(pred_changes)
        for ms in BOUNDARY_TOLERANCES_MS:
            matches[ms].extend(match_boundaries(ref_changes, pred_changes, ms / 1000))
        ref_segments = _segments(start, end, ref_changes)
        pred_segments = _segments(start, end, pred_changes)
        overseg += (end - start) * chord.overseg(ref_segments, pred_segments)
        underseg += (end - start) * chord.underseg(ref_segments, pred_segments)
    for ms, offsets in matches.items():
        prefix = f"boundary_{ms}ms"
        metrics.update(detection_metrics(prefix, len(offsets), *boundary_counts))
        metrics.update(error_metrics(prefix, offsets))
    metrics.update(
        oversegmentation=overseg / labeled, undersegmentation=underseg / labeled
    )
    return ChordScore(metrics, tuple(errors))
