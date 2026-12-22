from copy import deepcopy

import pytest
from scipy.io import wavfile

from runner.arrangement.score_render import compile_score, render_score


@pytest.fixture
def score():
    return {
        "capo": 2,
        "start": 0,
        "bar_seconds": 3,
        "grouping": [2, 2, 2],
        "shapes": {"Em": "022000", "C": "x32010"},
        "patterns": {"pick": "B 6 . - 23 U"},
        "phrases": {"hook": "C+Em@5 -"},
        "sections": [["Verse", "pick", "hook"]],
        "guide": "Pick evenly.",
    }


def test_compile_score_preserves_authored_timing_and_rests(score):
    events, diagnostics = compile_score(score, 6)
    assert diagnostics["bars"] == 2
    assert diagnostics["end_s"] == 6
    assert diagnostics["muted_string_substitutions"] == 1
    assert events[0][:3] == [0, 5, 5]
    assert events[1][:3] == [0.5, 5, 5]
    assert events[1][3] == 1
    assert any(event[:3] == [2, 2, 2] for event in events)
    assert all(event[0] + event[3] <= 3 for event in events)
    assert compile_score(deepcopy(score), 6) == (events, diagnostics)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("capo", True, "capo"),
        ("grouping", [0, 6], "grouping"),
        ("patterns", {"pick": "B"}, "expected 6 tokens"),
        ("patterns", {"pick": "B 6 . - 22 U"}, "invalid token"),
        ("phrases", {"hook": "C+Em@1"}, "change slots"),
        ("phrases", {"hook": "C+G@5"}, "unknown shape"),
        ("sections", [["Verse", "pick", "missing"]], "unknown phrase"),
        ("shapes", {"Em": "xxxxxx", "C": "x32010"}, "shapes.Em"),
    ],
)
def test_compile_score_rejects_invalid_input(score, field, value, message):
    score[field] = value
    with pytest.raises(ValueError, match=message):
        compile_score(score, 6)


def test_partial_end_and_wave_render(score, tmp_path):
    path = tmp_path / "performance.wav"
    events, diagnostics = render_score(score, 2.75, path)
    assert diagnostics["serious_overhang"]
    assert diagnostics["off_audio_slots"] == 6
    assert diagnostics["metrics"]["invalid_notes"] == 0
    assert diagnostics["metrics"]["rms"] > 0
    rate, audio = wavfile.read(path)
    assert len(audio) == round(rate * 2.75)
    assert all(event[0] + event[3] <= 2.75 for event in events)
