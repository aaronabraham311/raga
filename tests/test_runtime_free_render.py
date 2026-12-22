import numpy as np
import pytest
from scipy.io import wavfile

from runner.arrangement.free_render import render


def test_render_records_conflicts_and_writes_deterministic_audio(tmp_path):
    destination = tmp_path / "notes.wav"
    events = [
        [0.1, 6, 2, 0.5, 0.7],
        [0.2, 1, 9, 0.5, 0.5],
        [0.3, 6, 3, 0.5, 0.5],
        [0.4, 3, 0, 0.2, 0.4],
        [0.5, 7, 0, 0.2, 0.4],
        [float("nan"), 2, 2, 0.5, 0.8],
    ]
    feedback = render(events, 1, destination)
    rate, audio = wavfile.read(destination)
    assert rate == 22050
    assert audio.dtype == np.int16
    assert audio.shape == (rate,)
    assert np.any(audio)
    assert feedback["valid_notes"] == 4
    assert feedback["invalid_indices"] == [4, 5]
    assert feedback["same_string_overlaps"] == 1
    assert feedback["max_fret_span"] == 7
    assert feedback["max_polyphony"] == 3
    assert render(events, 1, tmp_path / "second.wav") == feedback
    assert destination.read_bytes() == (tmp_path / "second.wav").read_bytes()


@pytest.mark.parametrize("duration", [0, -1, 901, float("nan")])
def test_rejects_invalid_duration(tmp_path, duration):
    with pytest.raises(ValueError):
        render([], duration, tmp_path / "invalid.wav")


def test_empty_notes_render_silence(tmp_path):
    destination = tmp_path / "silent.wav"
    assert render([], 0.5, destination)["rms"] == 0
    _, audio = wavfile.read(destination)
    assert not np.any(audio)
