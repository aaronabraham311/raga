import io
import wave

import numpy as np
import pytest
from scipy.io import wavfile

from runner.audition import audition

RATE = 8000


def _wav(samples, rate=RATE):
    out = io.BytesIO()
    wavfile.write(out, rate, np.asarray(samples, dtype=np.int16))
    return out.getvalue()


def _chart(label):
    return [{"start": 0, "end": 1, "chord": label}]


def test_distinct_guides_are_rendered_on_full_source_then_cropped():
    samples = np.arange(RATE, dtype=np.int16)
    source = _wav(samples)
    original, current = _chart("C"), _chart("Dm")
    calls = []

    def overlay(wav, events):
        calls.append((wav, events))
        rate, pcm = wavfile.read(io.BytesIO(wav))
        return _wav(pcm + (100 if events == original else 200), rate)

    description, result = audition(
        source, original, current, {"start": 0.25, "end": 0.75}, overlay=overlay
    )
    rate, combined = wavfile.read(io.BytesIO(result))

    assert calls == [(source, original), (source, current)]
    assert rate == RATE
    assert len(combined) == 12000
    np.testing.assert_array_equal(combined[:4000], samples[2000:6000] + 100)
    np.testing.assert_array_equal(combined[4000:8000], np.zeros(4000))
    np.testing.assert_array_equal(combined[8000:], samples[2000:6000] + 200)
    assert "0.25000–0.75000s" in description
    assert "A (0.00000–0.50000s in playback)" in description
    assert "B (1.00000–1.50000s in playback)" in description
    assert (
        "original chart guide" in description and "current chart guide" in description
    )


def test_identical_chart_uses_clean_control_and_matches_mono_mix_format():
    left = np.arange(RATE, dtype=np.int16)
    right = left + 200
    source = _wav(np.column_stack((left, right)))
    chart = _chart("C")
    calls = []

    def overlay(wav, events):
        calls.append((wav, events))
        return _wav(left + 300)

    description, result = audition(
        source, chart, [chart[0].copy()], {"start": 0, "end": 0.25}, overlay=overlay
    )
    _, combined = wavfile.read(io.BytesIO(result))

    assert len(calls) == 1
    assert "clean source" in description
    assert len(combined) == 8000
    with wave.open(io.BytesIO(result)) as audio:
        assert audio.getnchannels() == 1
    np.testing.assert_array_equal(combined[:2000], left[:2000] + 100)
    np.testing.assert_array_equal(combined[2000:6000], np.zeros(4000))
    np.testing.assert_array_equal(combined[6000:], left[:2000] + 300)


@pytest.mark.parametrize(
    "check",
    [
        {"start": -1, "end": 1},
        {"start": 0, "end": 1.5},
        {"start": 0.5, "end": 0.5},
        {"start": 0, "end": float("nan")},
    ],
)
def test_rejects_invalid_passage_before_overlay(check):
    def overlay(wav, events):
        pytest.fail("The passage must be validated before synthesis")

    with pytest.raises(ValueError):
        audition(
            _wav(np.zeros(RATE)), _chart("C"), _chart("Dm"), check, overlay=overlay
        )


def test_rejects_guide_with_shifted_or_truncated_clock():
    source = _wav(np.zeros(RATE))
    with pytest.raises(
        ValueError, match="preserve the source sample rate and frame count"
    ):
        audition(
            source,
            _chart("C"),
            _chart("Dm"),
            {"start": 0, "end": 1},
            overlay=lambda wav, chart: _wav(np.zeros(RATE // 2)),
        )
