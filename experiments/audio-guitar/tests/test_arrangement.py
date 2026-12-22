import json
from itertools import pairwise

import numpy as np
import pytest
from arrangement import structure
from arrangement.perform import perform, voicing
from arrangement.probe import measure, restricted, run_queries
from arrangement.qa import accompaniment, pitch_classes
from scipy.io import wavfile


@pytest.fixture
def features():
    return {
        "flux": np.array([0.0, 1.0, 0.0, 3.0, 1.0, 0.0]),
        "chroma": np.arange(24.0).reshape(2, 12),
        "db": np.array([-60.0, -30.0, -20.0, -35.0, -45.0, -50.0]),
        "bass": np.arange(24.0).reshape(2, 12) / 24,
    }


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("np.mean(chroma, axis=0)", list(np.arange(12) + 6)),
        ("chroma.mean(axis=1)", [5.5, 17.5]),
        ("chroma.reshape(4,6)[1,:3]", [6.0, 7.0, 8.0]),
        ("signal.find_peaks(flux)", [1.0, 3.0]),
        ("sum(db < -40)", 3.0),
        ("np.diff(flux[1:5])", [-1.0, 3.0, -2.0]),
    ],
)
def test_probe_measurements(features, expression, expected):
    assert restricted(expression, features) == expected


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').getcwd()",
        "open('/tmp/example')",
        "np.load('/tmp/example')",
        "np.seterr(all='ignore')",
        "chroma.__class__",
        "chroma.tolist()",
        "chroma.astype(1)",
        "chroma.reshape(1, 1, 1, 24)",
        "[x for x in flux]",
        "(lambda: 1)()",
        "flux[[1,2]]",
        "flux[0] ** 9",
        "1e100",
        "flux / 0",
        "np.abs(-chroma[0,1])",
    ],
)
def test_probe_unsupported_or_unbounded(features, expression):
    assert run_queries([expression], features)[0][1] == "unavailable"


def test_probe_rejects_broadcast_explosion():
    expression = "big.reshape(1000,1) + big.reshape(1,1000)"
    assert run_queries([expression], {"big": np.arange(1000)})[0][1] == "unavailable"


def test_probe_limits_and_recovery(features):
    assert len(restricted("large", {"large": np.arange(500)})) == 36
    assert run_queries(
        ["x" * 241, "bad(", "chroma[1000]", "flux[::0]", "sum(flux)", "max(flux)"],
        features,
    ) == [
        ["x" * 240, "unavailable"],
        ["bad(", "unavailable"],
        ["chroma[1000]", "unavailable"],
        ["flux[::0]", "unavailable"],
        ["sum(flux)", 5.0],
    ]


def test_measure_on_stereo_synthetic_audio(tmp_path):
    rate = 44100
    times = np.arange(rate * 2) / rate
    wave = np.rint(12000 * np.sin(2 * np.pi * 220 * times)).astype(np.int16)
    path = tmp_path / "tone.wav"
    wavfile.write(path, rate, np.stack((wave, wave), axis=1))
    values = measure(path)
    assert set(values) == {"chroma", "bass", "db", "flux"}
    assert values["chroma"].shape == (21, 12)
    assert all(np.isfinite(v).all() for v in values.values())
    assert np.argmax(values["chroma"][10]) == 9


@pytest.mark.parametrize("capo", [0, 2, 5])
def test_voicings_match_all_chord_pitch_classes(capo):
    for root in ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"):
        for quality in ("", "m", "sus2", "sus4", "7", "maj7", "m7"):
            chord = root + quality
            notes, frets = voicing(chord, capo)
            assert {midi % 12 for _, midi in notes} == pitch_classes(chord)
            assert len(frets) == 6


def test_performance_preserves_meter_sections_rests_and_chord_edit(tmp_path):
    chart = {"duration": 4, "events": [{"start": 0, "end": 4, "chord": "C"}]}
    structure_data = {
        "sections": [
            {"start": 0, "end": 1.75, "group": "A"},
            {"start": 1.75, "end": 4, "group": "A"},
        ],
        "rests": [[1.25, 1.5]],
        "beats": [0, 0.75, 1.25, 1.75, 2.5, 3.0, 3.5],
        "grouping": [3, 2, 2],
        "bpm": 120,
    }
    plan = {
        "capo": 2,
        "parts": [[0, "full", 1], [1, "pick", 0.5]],
        "edits": [[2.5, 3.5, "Am"]],
    }
    path = tmp_path / "mock.wav"
    perform(chart, structure_data, plan, path)
    doc = json.loads(path.with_suffix(".json").read_text())
    assert doc["grouping"] == [3, 2, 2]
    assert [r["chord"] for r in doc["timeline"]] == ["C", "N", "C", "C", "Am", "C"]
    assert {r["section"] for r in doc["timeline"]} == {0, 1}
    assert all(a["end"] == b["start"] for a, b in pairwise(doc["timeline"]))
    assert accompaniment(path, 4, structure_data["rests"])["errors"] == []


def test_structure_regular_synthetic_repeats(tmp_path, monkeypatch):
    rate = 11025
    seconds = 54
    times = np.arange(rate * seconds) / rate
    # Same two-second C chord pulse pattern throughout.
    offset = times % 0.5
    amplitude = np.exp(-offset * 12) * np.where((times % 2) < 0.5, 1.0, 0.5)
    wave = (
        sum(np.sin(2 * np.pi * f * times) for f in (130.81, 164.81, 196.0, 523.25))
        * amplitude
    )
    wavfile.write(tmp_path / "pulse.wav", rate, (wave * 7000).astype(np.int16))
    chart = {
        "events": [
            {"start": t, "end": t + 2, "chord": "C"} for t in range(0, seconds, 2)
        ]
    }
    (tmp_path / "pulse.json").write_text(json.dumps(chart))
    for name in ("BASE", "CHARTS", "OUT"):
        monkeypatch.setattr(structure, name, tmp_path)
    structure.analyze("pulse")
    doc = json.loads((tmp_path / "pulse.json").read_text())
    assert doc["grouping"] == [2, 2, 2, 2]
    assert doc["bpm"] == pytest.approx(120, rel=0.03)
    assert doc["beats"] == sorted(set(doc["beats"]))
    assert all(0 <= beat <= seconds + 0.02 for beat in doc["beats"])
    assert max(s["end"] - s["start"] for s in doc["sections"]) < 25
    assert all(a["end"] == b["start"] for a, b in pairwise(doc["sections"]))
    assert any(len(occurrences) > 1 for occurrences in doc["repeats"].values())
