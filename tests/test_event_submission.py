import json

import pytest

from runner.arrangement.performance import submit_bytes


@pytest.mark.parametrize(
    "field,value",
    [
        ("start", 0),
        ("bar_seconds", 2),
        ("grouping", [2, 2]),
        ("shapes", {"Em": "022000"}),
        ("patterns", {"pick": "B . 12 ."}),
        ("phrases", {"verse": "Em -"}),
        ("sections", [["Verse", "pick", "verse"]]),
        ("fills", []),
    ],
)
def test_event_submission_rejects_chart_fields(tmp_path, field, value):
    score = dict(capo=0, guide="Synthetic", events=[[0, 1, 0, 0.2, 0.5]])
    score[field] = value
    target = tmp_path / "prior.wav"
    target.write_bytes(b"saved")
    with pytest.raises(ValueError, match="only events, capo and guide"):
        submit_bytes(json.dumps(score).encode(), 1, target)
    assert target.read_bytes() == b"saved"


@pytest.mark.parametrize(
    "score,message",
    [
        ([], "should be an object"),
        ({"capo": 0, "guide": "Synthetic"}, "timed guitar events"),
        ({"capo": True, "guide": "Synthetic", "events": [[0, 1, 0, 0.2, 0.5]]}, "capo"),
        ({"capo": 0, "guide": " ", "events": [[0, 1, 0, 0.2, 0.5]]}, "guide"),
        ({"capo": 0, "guide": "Synthetic", "events": "invalid"}, "array"),
    ],
)
def test_invalid_event_document_preserves_previous_render(tmp_path, score, message):
    target = tmp_path / "prior.wav"
    target.write_bytes(b"saved")
    with pytest.raises(ValueError, match=message):
        submit_bytes(json.dumps(score).encode(), 1, target)
    assert target.read_bytes() == b"saved"


@pytest.mark.parametrize(
    "event,field",
    [
        ([float("nan"), 1, 2, 0.2, 0.5], "time_seconds"),
        ([1, 1, 2, 0.2, 0.5], "time_seconds"),
        ([-0.1, 1, 2, 0.2, 0.5], "time_seconds"),
        ([0.5, True, 2, 0.2, 0.5], "string_number"),
        ([0.5, "2", 2, 0.2, 0.5], "string_number"),
        ([0.5, 2.00000001, 2, 0.2, 0.5], "string_number"),
        ([0.5, 7, 2, 0.2, 0.5], "string_number"),
        ([0.5, 1, float("inf"), 0.2, 0.5], "absolute_fret"),
        ([0.5, 1, 25, 0.2, 0.5], "absolute_fret"),
        ([0.5, 1, 1, 0.2, 0.5], "absolute_fret"),
        ([0.5, 1, 2, 0.004, 0.5], "duration_seconds"),
        ([0.5, 1, 2, 31, 0.5], "duration_seconds"),
        ([0.5, 1, 2, 0.2, float("-inf")], "velocity"),
        ([0.5, 1, 2, 0.2, 1.1], "velocity"),
    ],
)
def test_precise_field_errors_keep_original_event_indices(tmp_path, event, field):
    # Invalid event follows a later (valid) note: validation refers to input order.
    data = json.dumps(
        dict(capo=2, guide="Test", events=[[0.8, 6, 2, 0.1, 0.8], event])
    ).encode()
    with pytest.raises(ValueError, match=rf"events\[1\]\.{field}"):
        submit_bytes(data, 1, tmp_path / "guitar.wav")
    assert not (tmp_path / "guitar.wav").exists()


@pytest.mark.parametrize("data", [b"{invalid", b"\xff", b"{}"])
def test_invalid_json_does_not_render(tmp_path, data):
    with pytest.raises(ValueError):
        submit_bytes(data, 1, tmp_path / "guitar.wav")
    assert not list(tmp_path.iterdir())


def test_legacy_integral_float_positions_and_optional_capo(tmp_path):
    data = json.dumps(
        dict(
            guide="Let ring", events=[[0.5, 1.0, 3.0, 0.8, 0.5], [0, 2, 3.0, 0.2, 0.5]]
        )
    ).encode()
    result = submit_bytes(data, 1, tmp_path / "guitar.wav")
    assert result.score.capo == 0
    assert result.events[0][0] == 0  # Canonical chronological order.
    assert (
        result.events[-1][3] == 0.8
    )  # Render ends at recording EOF; request remains intact.
