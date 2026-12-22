import io
import wave

import numpy as np
import pytest
from scipy.io import wavfile

from runner.listening_tools import inspect_clip

RATE = 8000


def _wav(samples):
    buffer = io.BytesIO()
    wavfile.write(buffer, RATE, np.rint(samples * 20000).astype(np.int16))
    return buffer.getvalue()


def _tone(*midi):
    t = np.arange(RATE) / RATE
    return np.mean(
        [np.sin(2 * np.pi * 440 * 2 ** ((note - 69) / 12) * t) for note in midi], axis=0
    )


def _clip():
    return _wav(np.concatenate((_tone(48, 64, 67), _tone(50, 65, 69))))


def test_native_crop_preserves_exact_pcm_and_original_clock():
    source = _clip()
    text, excerpt = inspect_clip(
        source, [], {"tool": "listen", "start": 0.75, "end": 1.4}, audio=True
    )
    assert excerpt is not None
    assert "0.750–1.400s" in text
    with (
        wave.open(io.BytesIO(source)) as original,
        wave.open(io.BytesIO(excerpt)) as crop,
    ):
        original.setpos(6000)
        assert crop.getframerate() == RATE
        assert crop.getnframes() == 5200
        assert crop.readframes(5200) == original.readframes(5200)


def test_crop_accepts_half_sample_end_rounding():
    source = _wav(_tone(69))
    text, excerpt = inspect_clip(
        source,
        [],
        {"tool": "listen", "start": 0, "end": 1.00006},
        audio=True,
    )
    assert excerpt is not None
    assert "0.000–1.000s" in text
    with wave.open(io.BytesIO(excerpt)) as crop:
        assert crop.getnframes() == RATE
    with pytest.raises(ValueError, match="inside the clip"):
        inspect_clip(
            source,
            [],
            {"tool": "listen", "start": 0, "end": 1.00007},
            audio=True,
        )


def test_crop_accepts_prompt_duration_rounded_beyond_half_sample():
    rate = 192000
    count = rate + 1
    buffer = io.BytesIO()
    wavfile.write(buffer, rate, np.zeros(count, dtype=np.int16))
    displayed_end = round(count / rate, 5)
    assert displayed_end - count / rate > 0.5 / rate
    _, excerpt = inspect_clip(
        buffer.getvalue(),
        [],
        {"tool": "listen", "start": 0, "end": displayed_end},
        audio=True,
    )
    assert excerpt is not None
    with wave.open(io.BytesIO(excerpt)) as crop:
        assert crop.getnframes() == count


def test_slower_native_excerpt_preserves_pitch():
    source = _wav(_tone(69))
    text, excerpt = inspect_clip(
        source, [], {"tool": "listen", "start": 0, "end": 1, "speed": 0.5}, audio=True
    )
    assert excerpt is not None
    assert "0.5x" in text
    rate, samples = wavfile.read(io.BytesIO(excerpt))
    assert rate == RATE and len(samples) == RATE * 2
    center = samples[RATE // 2 : RATE * 3 // 2]
    frequency = np.argmax(np.abs(np.fft.rfft(center))) * RATE / len(center)
    assert frequency == pytest.approx(440, abs=2)


@pytest.mark.parametrize(
    "tool", ["listen", "pitch", "bass", "spectrum", "beats", "compare"]
)
def test_measurements_are_available_without_native_audio(tool):
    draft = [{"start": 0, "end": 2, "chord": "C"}]
    text, excerpt = inspect_clip(
        _clip(),
        draft,
        {"tool": tool, "start": 1, "end": 2, "chords": ["Dm", "C"]},
        audio=False,
    )
    assert excerpt is None
    assert "1.000–2.000s" in text
    if tool in ("listen", "pitch", "compare"):
        assert "1.00 " in text and "D" in text and "F" in text and "A" in text
    if tool in ("bass", "spectrum"):
        assert "D3:" in text
    if tool == "beats":
        assert "Attack candidates" in text
    if tool == "compare":
        assert "Dm:100%" in text and "C:0%" in text


def test_silence_and_stereo_antiphase():
    silence, _ = inspect_clip(
        _wav(np.zeros(RATE)), [], {"tool": "pitch", "start": 0, "end": 1}, audio=False
    )
    assert "No measurable signal" in silence
    tone = _tone(48, 64, 67)
    stereo = _wav(np.column_stack((tone, -tone)))
    text, _ = inspect_clip(
        stereo, [], {"tool": "pitch", "start": 0, "end": 1}, audio=False
    )
    assert all(note in text.splitlines()[1] for note in ("C", "E", "G"))


@pytest.mark.parametrize(
    "action",
    [
        {"tool": "exec", "start": 0, "end": 1},
        {"tool": "listen", "start": -0.1, "end": 1},
        {"tool": "listen", "start": 0, "end": 3},
        {"tool": "listen", "start": 1, "end": 1},
        {"tool": "listen", "start": float("nan"), "end": 1},
        {"tool": "listen", "start": True, "end": 1},
        {"tool": "listen", "start": 0, "end": 1, "speed": 0.1},
        {"tool": "pitch", "start": 0, "end": 1, "speed": 0.5},
        {"tool": "compare", "start": 0, "end": 1, "chords": "C"},
    ],
)
def test_rejects_invalid_queries(action):
    with pytest.raises(ValueError):
        inspect_clip(_clip(), [], action, audio=False)
