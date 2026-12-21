import numpy as np
import pytest
from mir_eval.transcription import match_notes

from evals.enums import ReferenceExclusion
from evals.schemas import MelodyReference, ReferenceNote, UnscoredSpan
from evals.scorers.melody import score_melody
from runner.enums import TranscriptionTask
from runner.schemas import MelodyEvent


def _reference(notes, masks=()):
    return MelodyReference(
        v=1,
        task=TranscriptionTask.MELODY,
        events=tuple(
            ReferenceNote(start=start, end=end, midi=midi) for start, end, midi in notes
        ),
        unscored=masks,
    )


def _prediction(notes):
    return tuple(
        MelodyEvent(start=start, end=end, midi=midi) for start, end, midi in notes
    )


def test_correct_notes_and_rests():
    notes = [(0.2, 1, 60), (1.5, 2, 62)]
    metrics = score_melody(_reference(notes), _prediction(notes), 3).metrics
    assert metrics["note_f1"] == 1
    assert metrics["note_with_offset_f1"] == 1
    assert metrics["duration_pitch_f1"] == 1
    assert metrics["onset_f1"] == 1
    assert metrics["labeled_seconds"] == 3
    assert metrics["reference_voiced_seconds"] == pytest.approx(1.3)


def test_truncated_note_and_wrong_octave():
    reference = _reference([(0, 1, 60), (1, 2, 62)])
    truncated = score_melody(
        reference, _prediction([(0, 0.1, 60), (1, 1.1, 62)]), 2
    ).metrics
    assert truncated["note_f1"] == 1
    assert truncated["note_with_offset_f1"] == 0
    assert truncated["duration_pitch_f1"] < 0.2
    octave = score_melody(reference, _prediction([(0, 1, 72), (1, 2, 74)]), 2).metrics
    assert octave["note_f1"] == 0
    assert octave["onset_f1"] == 1
    assert octave["octave_error_seconds"] == 2


def test_duplicate_predictions_never_reuse_a_reference():
    reference = _reference([(0.2, 1.0, 60)])
    prediction = _prediction([(0.19, 0.21, 60), (0.22, 1, 60)])
    result = score_melody(reference, prediction, 2)
    assert result.metrics["note_matches"] == 1
    assert result.metrics["note_precision"] == 0.5
    assert result.metrics["note_recall"] == 1
    assert len(result.extra_notes) == 1


@pytest.mark.parametrize(
    ("onset", "pitch", "expected"),
    [(0.25, 60.5, 1), (0.25001, 60.5, 0), (0.2, 60.500001, 0)],
)
def test_onset_pitch_tolerance_edges(onset, pitch, expected):
    reference = _reference([(0.2, 0.6, pitch)])
    prediction = _prediction([(onset, 0.6, 60)])
    metrics = score_melody(reference, prediction, 1).metrics
    assert metrics["note_matches"] == expected


@pytest.mark.parametrize(("offset", "expected"), [(1.2, 1), (1.20001, 0)])
def test_offset_tolerance_scales_with_reference_duration(offset, expected):
    reference = _reference([(0, 1, 60)])
    metrics = score_melody(reference, _prediction([(0, offset, 60)]), 2).metrics
    assert metrics["note_with_offset_matches"] == expected


def test_silence_and_hallucinated_notes():
    empty = _reference([])
    metrics = score_melody(empty, (), 2).metrics
    assert "note_f1" not in metrics
    assert "duration_pitch_f1" not in metrics
    assert metrics["reference_voiced_seconds"] == 0
    assert score_melody(empty, _prediction([(0, 1, 60)]), 2).metrics["note_f1"] == 0
    assert score_melody(_reference([(0, 1, 60)]), (), 2).metrics["note_f1"] == 0
    assert (
        score_melody(empty, _prediction([(0, 1, 60)]), 2).metrics["false_alarm_seconds"]
        == 1
    )


def test_masks_exclude_onsets_and_clip_offsets_without_creating_new_notes():
    mask = UnscoredSpan(start=0.7, end=1.3, reason=ReferenceExclusion.UNKNOWN)
    reference = _reference([(0.2, 1.1, 60), (1.4, 1.8, 62)], (mask,))
    prediction = _prediction([(0.2, 0.8, 60), (1.1, 1.3, 67), (1.4, 1.8, 62)])
    metrics = score_melody(reference, prediction, 2).metrics
    assert metrics["note_reference_count"] == 2
    assert metrics["note_prediction_count"] == 2
    assert metrics["note_with_offset_f1"] == 1
    assert metrics["duration_pitch_f1"] == 1
    assert metrics["labeled_coverage"] == pytest.approx(0.7)


def test_interannotator_masks_are_combined():
    ref_mask = UnscoredSpan(start=0.2, end=0.5, reason=ReferenceExclusion.UNKNOWN)
    pred_mask = UnscoredSpan(start=0.4, end=0.7, reason=ReferenceExclusion.EXCLUDED)
    reference = _reference([(0, 1, 60.2)], (ref_mask,))
    other = _reference([(0, 1, 60.3)], (pred_mask,))
    metrics = score_melody(
        reference, other.events, 1, prediction_masks=other.unscored
    ).metrics
    assert metrics["labeled_seconds"] == pytest.approx(0.5)
    assert metrics["note_with_offset_f1"] == 1
    assert metrics["duration_pitch_f1"] == 1


def test_matches_match_standard_mir_eval_away_from_rounding_edges():
    refs = [(0.2, 0.7, 60.1), (0.9, 1.1, 62), (1.35, 1.6, 64)]
    preds = [(0.22, 0.69, 60), (0.94, 1.3, 62), (1.35, 1.6, 76)]
    metrics = score_melody(_reference(refs), _prediction(preds), 2).metrics
    intervals_ref, intervals_pred = np.array(refs)[:, :2], np.array(preds)[:, :2]
    ref_hz, pred_hz = (
        440 * 2 ** ((np.array(notes)[:, 2] - 69) / 12) for notes in (refs, preds)
    )
    for name, ratio in (("note", None), ("note_with_offset", 0.2)):
        matching = match_notes(
            intervals_ref, ref_hz, intervals_pred, pred_hz, offset_ratio=ratio
        )
        assert metrics[f"{name}_matches"] == len(matching)
