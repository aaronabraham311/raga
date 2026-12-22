import io

import numpy as np
from scipy.io import wavfile

from runner.musical_feedback import _features, assess

RATE = 8000


def _wav(samples):
    file = io.BytesIO()
    wavfile.write(file, RATE, np.rint(samples * 22000).astype(np.int16))
    return file.getvalue()


def _chord(*midi, seconds=1):
    t = np.arange(round(RATE * seconds)) / RATE
    return np.mean(
        [np.sin(2 * np.pi * 440 * 2 ** ((note - 69) / 12) * t) for note in midi], axis=0
    )


def _chart(*pairs, duration=1):
    return [
        dict(start=start, end=end, chord=label)
        for (start, label), (end, _) in zip(
            pairs, (*pairs[1:], (duration, None)), strict=True
        )
    ]


def test_major_minor_and_root_errors_reduce_acoustic_fit():
    source = _wav(_chord(48, 64, 67))
    good = assess(source, _chart((0, "C")))
    minor = assess(source, _chart((0, "Cm")))
    root = assess(source, _chart((0, "F#")))
    assert 0 <= root["score"] < minor["score"] < good["score"] <= 1
    assert good["score"] - minor["score"] > 0.15
    assert minor["issues"] and "check C" in minor["issues"][0]
    assert root["issues"] and "pitch classes" in root["issues"][0]
    assert len(minor["issues"]) <= 4


def test_minor_and_inversion_do_not_solely_follow_bass():
    # C minor with the third in the bass. Quality and overall harmonic
    # support should favor C minor over a chord rooted on that bass note.
    source = _wav(_chord(51, 60, 67))
    good = assess(source, _chart((0, "Cm")))
    wrong_quality = assess(source, _chart((0, "C")))
    bass_as_root = assess(source, _chart((0, "Eb")))
    assert good["score"] > wrong_quality["score"] + 0.1
    assert good["score"] > bass_as_root["score"] + 0.1


def test_timing_error_produces_lower_score_and_suspect_boundary():
    source = _wav(np.concatenate((_chord(48, 64, 67), _chord(50, 65, 69))))
    correct = assess(source, _chart((0, "C"), (1, "Dm"), duration=2))
    late = assess(source, _chart((0, "C"), (1.45, "Dm"), duration=2))
    early = assess(source, _chart((0, "C"), (0.55, "Dm"), duration=2))
    assert correct["score"] - late["score"] > 0.08
    assert correct["score"] - early["score"] > 0.08
    assert any(
        "1.45s boundary" in issue or "shift" in issue for issue in late["issues"]
    )


def test_silence_prefers_n_and_identifies_low_signal():
    source = _wav(np.zeros(RATE))
    assert assess(source, _chart((0, "N"))) == {"score": 1.0, "issues": []}
    wrong = assess(source, _chart((0, "C")))
    assert wrong["score"] == 0.0
    assert "low signal" in wrong["issues"][0]


def test_silence_between_music_and_no_chord_in_music():
    source = _wav(np.concatenate((_chord(48, 64, 67), np.zeros(RATE))))
    correct = assess(source, _chart((0, "C"), (1, "N"), duration=2))
    sustained = assess(source, _chart((0, "C"), duration=2))
    all_silent = assess(source, _chart((0, "N"), duration=2))
    assert correct["score"] > max(sustained["score"], all_silent["score"]) + 0.2
    assert any("low signal" in issue for issue in sustained["issues"])
    assert any("pitch classes" in issue for issue in all_silent["issues"])


def test_repeated_assessments_reuse_the_same_features_without_mutating_inputs():
    source = _wav(_chord(48, 64, 67))
    chart = _chart((0, "C"))
    original = [event.copy() for event in chart]
    _features.cache_clear()
    first = assess(source, chart)
    assert assess(source, _chart((0, "Cm")))["score"] < first["score"]
    assert assess(source, chart) == first
    assert _features.cache_info().misses == 1
    assert _features.cache_info().hits == 2
    assert chart == original
