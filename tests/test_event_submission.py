import json

import pytest

from runner.arrangement.parsers import parse_accepted_result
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
    score = dict(
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
        capo=0,
        guide="Synthetic",
        events=[[0, 1, 0, 0.2, 0.5]],
    )
    score[field] = value
    target = tmp_path / "prior.wav"
    target.write_bytes(b"saved")
    with pytest.raises(ValueError, match="only events|sections"):
        submit_bytes(json.dumps(score).encode(), 1, target)
    assert target.read_bytes() == b"saved"


@pytest.mark.parametrize(
    "score,message",
    [
        ([], "should be an object"),
        ({"capo": 0, "guide": "Synthetic"}, "timed guitar events"),
        (
            {
                "measures": [dict(start=0, end=1, numerator=4, denominator=4)],
                "capo": True,
                "guide": "Synthetic",
                "events": [[0, 1, 0, 0.2, 0.5]],
            },
            "capo",
        ),
        (
            {
                "measures": [dict(start=0, end=1, numerator=4, denominator=4)],
                "capo": 0,
                "guide": " ",
                "events": [[0, 1, 0, 0.2, 0.5]],
            },
            "guide",
        ),
        (
            {
                "measures": [dict(start=0, end=1, numerator=4, denominator=4)],
                "capo": 0,
                "guide": "Synthetic",
                "events": "invalid",
            },
            "array",
        ),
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
        dict(
            measures=[dict(start=0, end=1, numerator=4, denominator=4)],
            capo=2,
            guide="Test",
            events=[[0.8, 6, 2, 0.1, 0.8], event],
        )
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
            measures=[dict(start=0, end=1, numerator=4, denominator=4)],
            guide="Let ring",
            events=[[0.5, 1.0, 3.0, 0.8, 0.5], [0, 2, 3.0, 0.2, 0.5]],
        )
    ).encode()
    result = submit_bytes(data, 1, tmp_path / "guitar.wav")
    assert result.score.capo == 0
    assert result.events[0][0] == 0  # Canonical chronological order.
    assert (
        result.events[-1][3] == 0.8
    )  # Render ends at recording EOF; request remains intact.
    assert len(result.score.measures) == 1


def test_measures_survive_publication_without_changing_audio(tmp_path):
    score: dict[str, object] = dict(
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
        guide="Synthetic",
        events=[[0, 1, 0, 0.2, 0.5]],
    )
    original = submit_bytes(json.dumps(score).encode(), 4, tmp_path / "old.wav")
    score["measures"] = [
        dict(start=0.25, end=1.75, numerator=3, denominator=4),
        dict(start=1.75, end=3.5, numerator=7, denominator=8),
        dict(start=3.75, end=4, numerator=4, denominator=4),
    ]
    score["chords"] = [
        dict(
            start=0,
            end=1,
            chord="Am",
            frets=[-1, 0, 2, 2, 1, 0],
            fingers=[0, 0, 2, 3, 1, 0],
        ),
        dict(start=1, end=2, chord="C/G"),
        dict(start=3, end=4, chord="N"),
    ]
    score["sections"] = [dict(start=0, end=4, name="Verse")]
    result = submit_bytes(json.dumps(score).encode(), 4, tmp_path / "new.wav")
    reopened = parse_accepted_result(result.model_dump_json().encode())
    assert reopened.score.model_dump()["measures"] == score["measures"]
    for field in ("chords", "sections"):
        assert reopened.score.model_dump()[field] == score[field]
    assert original.audio_sha256 == result.audio_sha256
    assert (tmp_path / "old.wav").read_bytes() == (tmp_path / "new.wav").read_bytes()


@pytest.mark.parametrize(
    "measures",
    [
        [],
        [dict(start=0, end=0, numerator=4, denominator=4)],
        [dict(start=1, end=0.5, numerator=4, denominator=4)],
        [dict(start=-0.5, end=1, numerator=4, denominator=4)],
        [dict(start=0, end=2, numerator=4, denominator=4)],
        [dict(start=0, end=1, numerator=0, denominator=4)],
        [dict(start=0, end=1, numerator=4, denominator=3)],
        [dict(start=0, end=1, numerator=True, denominator=4)],
        [dict(start=0, end=1, numerator=4, denominator=True)],
        [dict(start=float("nan"), end=1, numerator=4, denominator=4)],
        [dict(start=0, end=float("inf"), numerator=4, denominator=4)],
        [
            dict(start=0, end=0.6, numerator=4, denominator=4),
            dict(start=0.5, end=1, numerator=4, denominator=4),
        ],
        [
            dict(start=0.5, end=1, numerator=4, denominator=4),
            dict(start=0, end=0.5, numerator=4, denominator=4),
        ],
    ],
)
def test_invalid_measure_timing_preserves_previous_render(tmp_path, measures):
    score = dict(guide="Synthetic", events=[[0, 1, 0, 0.2, 0.5]], measures=measures)
    target = tmp_path / "prior.wav"
    target.write_bytes(b"saved")
    with pytest.raises(ValueError, match="measures"):
        submit_bytes(json.dumps(score).encode(), 1, target)
    assert target.read_bytes() == b"saved"


def test_accepted_result_rechecks_measure_bounds(tmp_path):
    result = submit_bytes(
        b'{"guide": "Synthetic", "events": [[0, 1, 0, 0.2, 0.5]], "measures": [{"start": 0, "end": 1, "numerator": 4, "denominator": 4}]}',
        1,
        tmp_path / "guitar.wav",
    ).model_dump()
    result["score"]["measures"] = [dict(start=0, end=2, numerator=4, denominator=4)]
    with pytest.raises(ValueError, match="measures"):
        parse_accepted_result(json.dumps(result).encode())


def test_measures_are_required_in_submissions_and_saved_results(tmp_path):
    payload: dict[str, object] = dict(guide="Synthetic", events=[[0, 1, 0, 0.2, 0.5]])
    with pytest.raises(ValueError, match="measures: Field required"):
        submit_bytes(json.dumps(payload).encode(), 1, tmp_path / "missing.wav")
    assert not (tmp_path / "missing.wav").exists()
    payload["measures"] = [dict(start=0, end=1, numerator=4, denominator=4)]
    result = submit_bytes(
        json.dumps(payload).encode(), 1, tmp_path / "guitar.wav"
    ).model_dump()
    del result["score"]["measures"]
    with pytest.raises(ValueError, match="Invalid or unsupported"):
        parse_accepted_result(json.dumps(result).encode())


@pytest.mark.parametrize(
    ("field", "span"),
    [
        ("chords", dict(start=0, end=1, chord="Am")),
        ("sections", dict(start=0, end=1, name="Intro")),
    ],
)
def test_annotation_bounds_on_submission_and_reload(tmp_path, field, span):
    data = dict(
        guide="Sparse",
        events=[[0, 1, 0, 0.2, 0.5]],
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
    )
    saved = submit_bytes(
        json.dumps(data).encode(), 1, tmp_path / "old.wav"
    ).model_dump()
    for key in ("chords", "sections"):
        saved["score"].pop(key)
    assert not parse_accepted_result(json.dumps(saved).encode()).score.chords
    for spans in ([span, span], [dict(span, end=2)], [dict(span, start=1)]):
        data[field] = spans
        saved["score"][field] = spans
        with pytest.raises(ValueError):
            submit_bytes(json.dumps(data).encode(), 1, tmp_path / "new.wav")
        with pytest.raises(ValueError):
            parse_accepted_result(json.dumps(saved).encode())


@pytest.mark.parametrize(
    "change",
    [
        dict(frets=[0, 1, 2]),
        dict(frets=[-1] * 6),
        dict(frets=[-2, 0, 2, 2, 1, 0]),
        dict(frets=[-1, 0, 2, 2, 1, 24]),
        dict(chord="N", frets=[-1, 0, 2, 2, 1, 0]),
        dict(fingers=[0, 0, 2, 3, 1, 0]),
        dict(frets=[-1, 0, 2, 2, 1, 0], fingers=[0, 0, 1, 3, 1, 0]),
        dict(frets=[-1, 0, 2, 2, 1, 0], fingers=[0, 1, 2, 3, 1, 0]),
    ],
)
def test_invalid_chord_voicing_rejected(tmp_path, change):
    score = dict(
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
        capo=1,
        guide="Synthetic",
        events=[[0, 1, 1, 0.2, 0.5]],
        chords=[dict(start=0, end=1, chord="Bbm") | change],
    )
    with pytest.raises(ValueError, match="chords"):
        submit_bytes(json.dumps(score).encode(), 1, tmp_path / "bad.wav")


@pytest.mark.parametrize("fingers", [None, "missing"])
def test_saved_frets_require_fingers_on_submission_but_old_results_open(
    tmp_path, fingers
):
    change: dict[str, object] = dict(
        start=0,
        end=1,
        chord="B7/D#",
        frets=[-1, -1, 1, 2, 0, 2],
        fingers=[0, 0, 1, 2, 0, 3],
    )
    score = dict(
        guide="Synthetic",
        events=[[0, 4, 1, 0.2, 0.5]],
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
        chords=[change],
    )
    target = tmp_path / "guitar.wav"
    accepted = submit_bytes(json.dumps(score).encode(), 1, target).model_dump()
    previous_audio = target.read_bytes()
    for chord in (change, accepted["score"]["chords"][0]):
        if fingers is None:
            chord["fingers"] = None
        else:
            del chord["fingers"]
    with pytest.raises(
        ValueError, match=r"chords\[0\]: Supply fingers for the saved frets"
    ):
        submit_bytes(json.dumps(score).encode(), 1, target)
    assert target.read_bytes() == previous_audio
    reopened = parse_accepted_result(json.dumps(accepted).encode())
    assert reopened.score.chords[0].fingers is None
    assert reopened.score.chords[0].frets == change["frets"]
