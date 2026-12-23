from contextlib import nullcontext

import numpy as np
import pytest
from mir_eval.transcription import precision_recall_f1_overlap

from evals.enums import ReferenceExclusion
from evals.schemas import NoteReferenceEvent, NotesReference, UnscoredSpan
from evals.scorers.notes import score_notes
from runner.enums import TranscriptionTask
from runner.schemas import NoteEvent


def reference(events, masks=()):
    return NotesReference(
        v=1,
        task=TranscriptionTask.NOTES,
        crop_start_s=5.0,
        events=tuple(
            NoteReferenceEvent(
                start=max(0.0, start),
                end=min(10.0, end),
                midi=pitch,
                source_start=5.0 + start,
                source_end=5.0 + end,
                track=i % 6,
                source_index=i // 6,
                onset_censored=start < 0,
                offset_censored=end > 10,
            )
            for i, (start, end, pitch) in enumerate(events)
        ),
        unscored=tuple(
            UnscoredSpan(start=a, end=b, reason=ReferenceExclusion.UNKNOWN)
            for a, b in masks
        ),
    )


def estimates(events):
    return tuple(NoteEvent(start=a, end=b, midi=p) for a, b, p in events)


@pytest.mark.parametrize(
    "events,predicted,tp,fp,fn",
    [
        ([(0.2, 0.9, 60), (0.2, 0.7, 64)], [(0.2, 0.9, 60), (0.2, 0.7, 64)], 2, 0, 0),
        ([(0.2, 0.9, 60), (0.6, 1.1, 60)], [(0.2, 0.9, 60)], 1, 0, 1),
        ([(0.2, 0.9, 60), (0.2, 0.9, 60)], [(0.2, 0.9, 60)], 1, 0, 1),
        ([(0.2, 0.9, 60)], [(0.2, 0.9, 60), (0.2, 0.9, 60)], 1, 1, 0),
        ([(0.2, 0.9, 60.2)], [(0.2, 0.9, 60.2)], 1, 0, 0),
        ([(0.2, 0.9, 60)], [], 0, 0, 1),
        ([], [(0.2, 0.9, 60)], 0, 1, 0),
    ],
)
def test_polyphonic_counts_and_pinned_evaluator(events, predicted, tp, fp, fn):
    score = score_notes(reference(events), estimates(predicted), 10.0)
    m = score.metrics
    assert m["note_matches"] == tp
    assert m["note_prediction_count"] - tp == fp
    assert m["note_reference_count"] - tp == fn
    assert m["note_f1"] == pytest.approx(2 * tp / (2 * tp + fp + fn))
    for offsets, prefix in [(None, "note"), (0.2, "note_with_offset")]:
        with (
            pytest.warns(UserWarning) if not events or not predicted else nullcontext()
        ):
            _, _, expected, _ = precision_recall_f1_overlap(
                np.array([(a, b) for a, b, _ in events]).reshape(-1, 2),
                440 * np.exp2((np.array([p for _, _, p in events]) - 69) / 12),
                np.array([(a, b) for a, b, _ in predicted]).reshape(-1, 2),
                440 * np.exp2((np.array([p for _, _, p in predicted]) - 69) / 12),
                offset_ratio=offsets,
            )
        assert m[f"{prefix}_f1"] == pytest.approx(expected)


def test_carry_in_has_no_attack_credit_and_can_explain_only_one_estimate():
    ref = reference([(-0.3, 0.4, 60)])
    score = score_notes(ref, estimates([(0, 0.4, 60), (0, 0.4, 60)]), 10)
    assert score.metrics["note_reference_count"] == 0
    assert score.metrics["note_boundary_explained_count"] == 1
    assert score.metrics["note_prediction_count"] == 1
    assert score.metrics["note_f1"] == 0
    silent = score_notes(ref, estimates([(0, 0.4, 60)]), 10)
    assert "note_f1" not in silent.metrics


def test_real_attack_precedes_carry_in_explanation_even_with_ambiguous_match():
    score = score_notes(
        reference([(-0.3, 0.4, 60), (0.03, 0.5, 60)]),
        estimates([(0, 0.4, 60), (0.07, 0.5, 60)]),
        10,
    )
    assert score.metrics["note_matches"] == 1
    assert score.metrics["note_boundary_explained_count"] == 1
    assert score.metrics["note_f1"] == 1
    assert score.primary.matches[0].prediction_index == 1
    assert score.primary.explained[0].prediction_index == 0


def test_right_censored_release_is_not_an_offset_target():
    score = score_notes(reference([(9.5, 10.5, 60)]), estimates([(9.5, 10, 60)]), 10)
    assert score.metrics["note_f1"] == 1
    assert score.metrics["note_with_offset_reference_count"] == 0
    assert score.metrics["note_with_offset_boundary_explained_count"] == 1
    assert "note_with_offset_f1" not in score.metrics


def test_masks_are_fixed_onsets_and_do_not_create_an_attack():
    score = score_notes(
        reference([(0.2, 0.8, 60), (1.5, 2.5, 64)], [(0, 0.3), (2, 3)]),
        estimates([(0.2, 0.8, 60), (1.5, 2.5, 64)]),
        10,
    )
    assert score.metrics["note_matches"] == 1
    assert score.metrics["note_masked_prediction_count"] == 1
    assert score.metrics["note_f1"] == 1
    assert score.metrics["note_with_offset_reference_count"] == 0
    assert score.metrics["note_with_offset_boundary_explained_count"] == 1


def test_known_silence_is_undefined_and_overrun_is_rejected():
    score = score_notes(reference([]), (), 10)
    assert "note_f1" not in score.metrics
    assert score.metrics["note_prediction_count"] == 0
    with pytest.raises(ValueError, match="exceeds"):
        score_notes(reference([]), estimates([(0, 11, 60), (1, 2, 62)]), 10)


@pytest.mark.parametrize("difference", [0.0499, 0.05, 0.05001, 0.0501])
def test_tolerance_numerics_match_pinned_library(difference):
    actual = score_notes(
        reference([(0.2, 0.9, 60)]), estimates([(0.2 + difference, 0.9, 60)]), 10
    )
    _, _, expected, _ = precision_recall_f1_overlap(
        np.array([[0.2, 0.9]]),
        np.array([440 * 2 ** ((60 - 69) / 12)]),
        np.array([[0.2 + difference, 0.9]]),
        np.array([440 * 2 ** ((60 - 69) / 12)]),
        offset_ratio=None,
    )
    assert actual.metrics["note_f1"] == expected


def test_assignment_is_deterministic_and_round_trips():
    ref = reference([(0.2, 0.9, 60), (0.2, 0.9, 60)])
    predicted = estimates([(0.2, 0.9, 60), (0.2, 0.9, 60)])
    first = score_notes(ref, predicted, 10)
    assert score_notes(ref, predicted, 10).model_dump_json() == first.model_dump_json()
    assert type(first).model_validate_json(first.model_dump_json()) == first


