import pytest

from evals.enums import ReferenceExclusion
from evals.schemas import ChordReference, ReferenceChord, UnscoredSpan
from evals.scorers.chord_labels import prediction_label
from evals.scorers.chords import match_boundaries, score_chords
from runner.enums import TranscriptionTask
from runner.schemas import ChordEvent, ChordPrediction


def _reference(events, unscored=()):
    return ChordReference(
        v=1,
        task=TranscriptionTask.CHORDS,
        events=tuple(
            ReferenceChord(start=start, end=end, chord=label)
            for start, end, label in events
        ),
        unscored=unscored,
    )


def _prediction(events):
    return ChordPrediction(
        v=1,
        task=TranscriptionTask.CHORDS,
        events=tuple(
            ChordEvent(start=start, end=end, chord=label)
            for start, end, label in events
        ),
    )


def test_harmony_quality_and_timing_are_independent():
    reference = _reference([(0, 1, "C:maj"), (1, 2, "D:min")])
    prediction = _prediction([(0, 1, "C"), (1, 2, "D")])
    result = score_chords(reference, prediction, 2)
    assert result.metrics["root_accuracy"] == 1
    assert result.metrics["major_minor_accuracy"] == 0.5
    assert result.metrics["boundary_250ms_f1"] == 1
    assert result.errors[0].start == 1


def test_shifted_boundaries_and_signed_error():
    reference = _reference([(0, 1, "C:maj"), (1, 2, "D:min")])
    prediction = _prediction([(0, 1.2, "C"), (1.2, 2, "Dm")])
    metrics = score_chords(reference, prediction, 2).metrics
    assert metrics["boundary_250ms_f1"] == 1
    assert metrics["boundary_100ms_f1"] == 0
    assert metrics["boundary_250ms_mean_signed_error_ms"] == pytest.approx(200)
    assert metrics["major_minor_accuracy"] == pytest.approx(0.9)


def test_one_to_one_matching_and_tolerance_edges():
    assert match_boundaries([1], [0.9, 1.01], 0.1) == pytest.approx([0.01])
    assert len(match_boundaries([1, 1.2], [1.1], 0.1)) == 1
    assert match_boundaries([1], [1.25], 0.25) == [0.25]
    assert match_boundaries([1], [1.25001], 0.25) == []


def test_duplicate_splits_missing_changes_and_segmentation():
    reference = _reference([(0, 1, "C:maj"), (1, 2, "D:min")])
    same = _prediction([(0, 0.5, "C"), (0.5, 1, "Cmaj"), (1, 2, "Dm")])
    metrics = score_chords(reference, same, 2).metrics
    assert metrics["boundary_250ms_prediction_count"] == 1
    assert metrics["boundary_250ms_f1"] == 1
    assert metrics["oversegmentation"] == 1
    missing = score_chords(reference, _prediction([(0, 2, "C")]), 2).metrics
    assert missing["boundary_250ms_f1"] == 0
    assert missing["undersegmentation"] < 1
    extra = _prediction([(0, 0.9, "C"), (0.9, 1.1, "Dm"), (1.1, 2, "F")])
    metrics = score_chords(reference, extra, 2).metrics
    assert metrics["boundary_250ms_matches"] == 1
    assert metrics["boundary_250ms_prediction_count"] == 2


def test_unknown_masks_do_not_create_boundary_matches_and_n_is_explicit():
    reference = _reference(
        [(0, 2, "C:maj"), (3, 4, "N")],
        (UnscoredSpan(start=1, end=1.5, reason=ReferenceExclusion.EXCLUDED),),
    )
    prediction = _prediction(
        [(0, 1.1, "C"), (1.1, 1.3, "G"), (1.3, 3, "C"), (3, 4, "N")]
    )
    metrics = score_chords(reference, prediction, 4).metrics
    assert metrics["labeled_seconds"] == 2.5
    assert metrics["root_accuracy"] == 1
    assert metrics["no_chord_accuracy"] == 1
    assert "boundary_250ms_f1" not in metrics
    assert metrics["boundary_250ms_prediction_count"] == 0


def test_guitarset_inversions_extensions_and_enharmonic_names():
    reference = _reference([(0, 1, "A#:min7/5"), (1, 2, "F:maj(#11)/1")])
    prediction = _prediction([(0, 1, "Bbm7/F"), (1, 2, "F")])
    metrics = score_chords(reference, prediction, 2).metrics
    assert metrics["root_accuracy"] == 1
    assert metrics["inversion_accuracy"] == 1
    assert metrics["tetrad_accuracy"] == 1
    assert metrics["extended_chord_accuracy"] == 0.5
    assert metrics["major_minor_accuracy_eligible_seconds"] == 2


def test_unsupported_predictions_are_wrong_and_out_of_vocabulary_ref_coverage():
    reference = _reference([(0, 1, "C:dim"), (1, 2, "N"), (2, 3, "C:maj")])
    prediction = _prediction([(0, 1, "Cm"), (1, 2, "Gfoo"), (2, 3, "C")])
    metrics = score_chords(reference, prediction, 3).metrics
    assert metrics["unsupported_prediction_seconds"] == 1
    assert metrics["root_accuracy"] == pytest.approx(2 / 3)
    assert metrics["major_minor_accuracy_eligible_seconds"] == 2
    assert metrics["major_minor_accuracy"] == 0.5
    assert metrics["no_chord_accuracy"] == 0


@pytest.mark.parametrize(
    ("symbol", "label"),
    [
        ("C#m7b5", "C#:hdim7"),
        ("C/E", "C:maj/3"),
        ("Bbmaj7", "Bb:maj7"),
        ("N", "N"),
        ("Cfoo", "X"),
        ("D7(b9)", "D:7(b9)"),
    ],
)
def test_lead_sheet_normalization(symbol, label):
    assert prediction_label(symbol) == label
