import pytest

from runner.enums import TranscriptionTask
from runner.parsers import parse_chord_starts
from runner.schemas import TranscriptionJob
from runner.selective_review import disagreement, preserve_boundaries, selective_review

JOB = TranscriptionJob(v=1, id="clip", task=TranscriptionTask.CHORDS, duration_s=10)


def chart(*pairs):
    return parse_chord_starts(JOB, [list(p) for p in pairs])


def test_budget_routing_and_initial_clock():
    initial = chart((0, "C7/E"), (5, "Dm"))

    def review():
        return chart((0, "A"), (4.7, "Dm"))

    assert disagreement(JOB, initial, chart((0, "C"), (5, "Dm7"))) == 0
    assert (
        selective_review(
            JOB, initial, chart((0, "C"), (6.99, "Dm")), review=lambda: pytest.fail()
        )
        == initial
    )
    assert selective_review(
        JOB, initial, chart((0, "C"), (7, "Dm")), review=review
    ) == chart((0, "A"), (5, "Dm"))


def test_dominant_overlap_and_ties():
    first = chart((0, "C"), (4, "Dm"), (8, "E"))
    revision = chart(
        (0, "Ab"), (1.2, "C"), (3, "G#"), (4, "Em"), (6, "Dm"), (8, "G7"), (9, "G")
    )
    assert preserve_boundaries(JOB, first, revision) == chart(
        (0, "Ab"), (4, "Dm"), (8, "G7")
    )


def test_silence_unknown_and_invalid():
    assert disagreement(JOB, chart((0, "N")), chart((0, "N"))) == 0
    unknown = chart((0, "Csus2"))
    assert disagreement(JOB, unknown, unknown) == 1
    with pytest.raises(ValueError):
        preserve_boundaries(JOB, unknown, [dict(start=0, end=7, chord="C")])
