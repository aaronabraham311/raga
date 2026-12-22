import io
import json
import wave

import numpy as np
import pytest

from runner.enums import TranscriptionTask
from runner.parsers import parse_chord_starts, parse_revision
from runner.rehearsal import rehearse
from runner.schemas import TranscriptionJob

JOB = TranscriptionJob(v=1, id="song", task=TranscriptionTask.CHORDS, duration_s=1.0)
DRAFT = parse_chord_starts(JOB, [[0, "F#"], [0.5, "Bb"]])


def wav_bytes():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, 8000, 8000, "NONE", ""))
        t = np.arange(8000) / 8000
        f.writeframes(
            sum(3500 * np.sin(t * 2 * np.pi * hz) for hz in [261.63, 329.6, 392])
            .astype("<i2")
            .tobytes()
        )
    return buf.getvalue()


def test_apply_intervals():
    chart = parse_revision(
        JOB,
        DRAFT,
        dict(tool="submit", edits=[[0.2, 0.4, "A"], [0.4, 0.65, "A"]]),
        native=False,
    )
    assert chart == parse_chord_starts(JOB, [[0, "F#"], [0.2, "A"], [0.65, "Bb"]])
    assert DRAFT[1]["start"] == 0.5


@pytest.mark.parametrize(
    "bad",
    [
        dict(edits=[[0, 0.5, "A"], [0.4, 0.8, "B"]]),
        dict(edits=[[0, 1.1, "A"]]),
        dict(edits=[[True, 1, "A"]]),
        dict(keep=False),
        dict(chart=[[0, "A"]], keep=True),
        dict(checks=[dict(tool="listen")]),
    ],
)
def test_invalid_edit(bad):
    with pytest.raises(ValueError):
        parse_revision(JOB, DRAFT, dict(tool="submit", **bad), native=True)


@pytest.mark.parametrize("native", [True, False])
def test_multiple_rounds(native):
    listen = dict(tool="listen", start=0, end=1)
    checks = [listen, dict(tool="bass", start=0, end=1)]
    commands = iter(
        [
            dict(tool="review", keep=True, checks=checks),
            dict(tool="review", edits=[[0, 1, "C"]], checks=checks, heard="stable C"),
            *[dict(tool="review", keep=True, checks=checks)] * 12,
            dict(tool="submit", chart=[[0, "Cx"]]),
            dict(tool="submit"),
        ]
    )
    steps = []
    inputs = []

    def ask(p, w):
        inputs.append((p, w))
        return json.dumps(next(commands))

    def voicing(chord):
        if chord == "Cx":
            raise ValueError("unsupported voicing")

    result = rehearse(
        JOB,
        wav_bytes(),
        DRAFT,
        DRAFT,
        native=native,
        ask=ask,
        consult=lambda p, w: "A",
        overlay=lambda w, e: w,
        voicing=voicing,
        checkpoint=steps.append,
    )
    assert result == parse_chord_starts(JOB, [[0, "C"]])
    assert all((w is not None) == native for _, w in inputs[:-1])
    assert len(steps) == 16 and steps[-1]["submitted"]
    assert "unsupported voicing" in steps[-2]["observation"]
    assert steps[0]["feedback"]["score"] < steps[1]["feedback"]["score"]
    assert "stable C" in inputs[2][0] and "Low-band peaks" in inputs[2][0]
    assert steps[4]["progress"]["stalled"] and "stable" in inputs[5][0]
    assert inputs[13][0].count("Low-band peaks") == 1


def test_interrupted_advisor_preserves_candidate():
    class BudgetStop(Exception):
        pass

    def consult(p, w):
        raise BudgetStop()

    steps = []
    cmd = dict(tool="review", chart=[[0, "C"]], checks=[dict(tool="consult")])
    with pytest.raises(BudgetStop):
        rehearse(
            JOB,
            wav_bytes(),
            DRAFT,
            DRAFT,
            native=False,
            ask=lambda p, w: json.dumps(cmd),
            consult=consult,
            overlay=lambda w, e: w,
            voicing=lambda c: None,
            checkpoint=steps.append,
        )
    assert steps[0]["events"] == parse_chord_starts(JOB, [[0, "C"]])
    assert not steps[0]["submitted"]


def test_direct_measurements_keep_current_chart():
    from runner.parsers import parse_review_action

    check = {"tool": "bass", "start": 0, "end": 1}
    for raw in [
        json.dumps(check),
        json.dumps(dict(tool="review", checks=[check], edits=[])),
        json.dumps(dict(tool="review", checks=[check])),
    ]:
        parsed = parse_review_action(raw)
        assert parsed["checks"] == [check] and parsed["keep"]
    assert len(parse_review_action("\n".join([json.dumps(check)] * 2))["checks"]) == 2
    with pytest.raises(ValueError):
        parse_review_action(json.dumps(check) + '\n{"tool":"submit"}')
    with pytest.raises(ValueError):
        parse_review_action(json.dumps(dict(**check, chart=[[0, "C"]])))


@pytest.mark.parametrize("native", [True, False])
def test_light_session_hears_a_pair_and_chooses_feedback(native):
    inputs = []
    steps = []
    commands = iter(
        [
            dict(
                tool="review",
                edits=[[0, 1, "C"]],
                checks=[dict(tool="ab", start=0.1, end=0.7)],
                heard="held C",
            ),
            dict(tool="feedback"),
            dict(tool="submit"),
        ]
    )

    def ask(p, w):
        inputs.append((p, w))
        return json.dumps(next(commands))

    advisors = []

    def consult(p, w):
        advisors.append((p, w))
        return "B fits"

    result = rehearse(
        JOB,
        wav_bytes(),
        DRAFT,
        DRAFT,
        native=native,
        ask=ask,
        consult=consult,
        overlay=lambda w, e: w,
        voicing=lambda c: None,
        checkpoint=steps.append,
        light=True,
    )
    assert result == parse_chord_starts(JOB, [[0, "C"]])
    assert all("Acoustic fit" not in p for p, w in inputs)
    assert (
        "Independent estimate" in inputs[0][0]
        and "Independent estimate" not in inputs[1][0]
    )
    assert "held C" in inputs[1][0]
    assert "Possible acoustic issues" in inputs[2][0]
    if native:
        assert not advisors and "A/B" in inputs[1][0]
        audio = inputs[1][1]
    else:
        assert "B fits" in inputs[1][0] and "A/B" in advisors[0][0]
        audio = advisors[0][1]
    with wave.open(io.BytesIO(audio)) as f:
        assert f.getnframes() == 13600


def test_light_listener_retains_advice_and_allows_combined_edits():
    prompts = []
    steps = []
    replies = iter(
        [
            dict(tool="consult", start=0, end=1, edits=[[0, 1, "C"]]),
            dict(tool="bass", start=0, end=1),
            dict(tool="submit"),
        ]
    )

    def ask(prompt, wav):
        prompts.append(prompt)
        return json.dumps(next(replies))

    result = rehearse(
        JOB,
        wav_bytes(),
        DRAFT,
        DRAFT,
        native=False,
        ask=ask,
        consult=lambda p, w: "Sustained C",
        overlay=lambda w, e: w,
        voicing=lambda c: None,
        checkpoint=steps.append,
        light=True,
    )
    assert result == parse_chord_starts(JOB, [[0, "C"]])
    assert "Sustained C" in prompts[-1] and "Audio-only spectral cues" in prompts[-1]


def test_tools_on_request():
    inputs = []
    steps = []
    replies = iter([dict(tool="help"), dict(tool="submit")])

    def ask(p, w):
        inputs.append(p)
        return json.dumps(next(replies))

    assert (
        rehearse(
            JOB,
            wav_bytes(),
            DRAFT,
            DRAFT,
            native=True,
            ask=ask,
            consult=lambda p, w: "",
            overlay=lambda w, e: w,
            voicing=lambda c: None,
            checkpoint=steps.append,
            light=True,
        )
        == DRAFT
    )
    assert "original seconds" in inputs[1] and "Invalid command" not in inputs[1]


def test_whitespace_keys_and_implicit_whole_clip_beats():
    from runner.parsers import parse_review_action

    with pytest.raises(ValueError, match="Duplicate command field"):
        parse_review_action('{" tool":"review","tool":"submit"}')
    replies = iter(
        ['{" tool":"review","checks":[{"tool ":"beats"}]}', '{"tool":"submit"}']
    )
    steps = []
    rehearse(
        JOB,
        wav_bytes(),
        DRAFT,
        DRAFT,
        native=True,
        ask=lambda p, w: next(replies),
        consult=lambda p, w: "",
        overlay=lambda w, e: w,
        voicing=lambda c: None,
        checkpoint=steps.append,
        light=True,
    )
    assert "Attack candidates" in steps[0]["observation"]


def test_bad_requests_do_not_look_like_convergence():
    commands = iter(
        ["nonsense", '{"tool":"listen","start":-2,"end":2}'] * 4 + ['{"tool":"submit"}']
    )
    steps = []
    rehearse(
        JOB,
        wav_bytes(),
        DRAFT,
        DRAFT,
        native=True,
        ask=lambda p, w: next(commands),
        consult=lambda p, w: "",
        overlay=lambda w, e: w,
        voicing=lambda c: None,
        checkpoint=steps.append,
        light=True,
    )
    assert len(steps) == 9 and all(not s["progress"]["stalled"] for s in steps)
