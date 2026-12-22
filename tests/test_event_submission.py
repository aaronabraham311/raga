import json

import pytest

from runner.arrangement.studio_tools import submit_bytes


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
        ([], "score object"),
        ({"capo": 0, "guide": "Synthetic"}, "timed guitar events"),
        ({"capo": True, "guide": "Synthetic", "events": [[0, 1, 0, 0.2, 0.5]]}, "capo"),
        ({"capo": 0, "guide": " ", "events": [[0, 1, 0, 0.2, 0.5]]}, "playing guide"),
        ({"capo": 0, "guide": "Synthetic", "events": "invalid"}, "array"),
    ],
)
def test_invalid_event_document_preserves_previous_render(tmp_path, score, message):
    target = tmp_path / "prior.wav"
    target.write_bytes(b"saved")
    with pytest.raises(ValueError, match=message):
        submit_bytes(json.dumps(score).encode(), 1, target)
    assert target.read_bytes() == b"saved"
