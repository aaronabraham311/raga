import io

import numpy as np
from scipy.io import wavfile

from runner.relisten import evidence


def _wav(samples: np.ndarray, rate: int = 8000) -> bytes:
    output = io.BytesIO()
    wavfile.write(output, rate, (samples * 32767).astype(np.int16))
    return output.getvalue()


def _chord(*notes: int) -> np.ndarray:
    times = np.arange(8000) / 8000
    return np.mean(
        [np.sin(2 * np.pi * 440 * 2 ** ((note - 69) / 12) * times) for note in notes],
        axis=0,
    )


def test_evidence_recovers_pitch_changes_and_low_notes_from_audio():
    samples = np.concatenate((_chord(48, 64, 67), _chord(50, 65, 69)))
    report = evidence(
        _wav(samples),
        [
            {"start": 0, "end": 0.8, "chord": "E"},
            {"start": 0.8, "end": 2, "chord": "Ab"},
        ],
    )

    rows = report.splitlines()[1].split(" | ")
    first = rows[0].split()[1]
    second = rows[-1].split()[1]
    assert set(first.split("/")[0].split(",")) == {"C", "E", "G"}
    assert first.endswith("/C")
    assert set(second.split("/")[0].split(",")) == {"D", "F", "A"}
    assert second.endswith("/D")
    change_times = report.split("Harmonic changes (s): ")[1].split(". Attacks")[0]
    assert any(abs(float(time) - 1.0) <= 0.2 for time in change_times.split(","))
    attacks = report.split("Attacks (s): ")[1].split(". Draft")[0]
    assert any(abs(float(time) - 1.0) <= 0.05 for time in attacks.split(","))
    assert "Draft boundaries (s): 0.80" in report
    assert "Ab" not in report


def test_silence_and_antiphase_stereo():
    assert "no measurable signal" in evidence(_wav(np.zeros(8000)), [])
    ch = _chord(48, 64, 67)
    mono = evidence(_wav(ch), [])
    stereo = evidence(_wav(np.column_stack((ch, -ch))), [])
    assert stereo == mono


def test_twenty_second_report_is_compact():
    samples = np.tile(np.concatenate((_chord(49, 66, 70), _chord(51, 68, 73))), 10)
    events = [{"start": i / 2, "end": (i + 1) / 2, "chord": "C"} for i in range(40)]
    report = evidence(_wav(samples), events)
    assert len(report) < 1400
    assert len(report.splitlines()[1].split(" | ")) == 40
