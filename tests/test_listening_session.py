import io
import json
import wave

import numpy as np
import pytest

from runner.enums import TranscriptionTask
from runner.listening_session import explore
from runner.parsers import parse_chord_starts
from runner.schemas import TranscriptionJob


def source():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, 8000, 8000, "NONE", ""))
        f.writeframes(
            (1000 * np.sin(440 * 2 * np.pi * np.arange(8000) / 8000))
            .astype("<i2")
            .tobytes()
        )
    return buf.getvalue()


@pytest.mark.parametrize("native", [True, False])
def test_choose_own_evidence_and_submit(native):
    job = TranscriptionJob(
        v=1, id="clip", task=TranscriptionTask.CHORDS, duration_s=1.0
    )
    draft = parse_chord_starts(job, [[0, "C"]])
    commands = iter(
        [{"tool": "listen", "start": 0.1, "end": 0.8}] * 12
        + [
            {"tool": "revise", "chart": [[0, "Am"]]},
            {"tool": "mix", "start": 0, "end": 1},
            {"tool": "consult", "start": 0.25, "end": 0.75, "question": "bass?"},
            {"tool": "submit", "chart": [[-1, "C"]]},
            {"tool": "submit"},
        ]
    )
    calls, advice, steps = [], [], []

    def ask(prompt, wav):
        calls.append((prompt, wav))
        return json.dumps(next(commands))

    def consult(prompt, wav):
        advice.append((prompt, wav))
        return "Listen for an A"

    events = explore(
        job,
        source(),
        draft,
        draft,
        native=native,
        ask=ask,
        consult=consult,
        checkpoint=steps.append,
        overlay=lambda wav, events: wav,
    )
    assert events[0]["chord"] == "Am" and draft[0]["chord"] == "C"
    assert len(steps) == 17 and steps[-1]["submitted"]
    assert "Invalid command" in steps[-2]["observation"]
    assert all((wav is not None) == native for _, wav in calls[:13])
    assert len(advice) == (1 if native else 2)
    assert "bass?" in advice[-1][0] and "Listen for an A" in calls[-1][0]
    with wave.open(io.BytesIO(advice[-1][1])) as clip:
        assert clip.getnframes() == 4000


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e900"])
def test_reject_nonfinite_commands_before_checkpoint(number):
    from runner.parsers import parse_listening_action

    with pytest.raises(ValueError):
        parse_listening_action('{"tool":"listen","extra":[' + number + "]}")
