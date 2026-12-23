import io
import json
import os
import wave

import numpy as np
import pytest
from scipy.io import wavfile

from runner.arrangement.free_render import render
from runner.arrangement.performance import submit, submit_bytes
from runner.arrangement.studio_tools import listen, listen_bytes


def wav_bytes(samples, rate=22050):
    stream = io.BytesIO()
    wavfile.write(stream, rate, samples)
    return stream.getvalue()


@pytest.mark.parametrize("dtype", ["int16", "int32", "float32", "float64"])
def test_stereo_crop_keeps_relative_levels_and_strips_metadata(tmp_path, dtype):
    track = np.repeat([0.0, 0.2, -0.4], 48000)
    stereo = np.column_stack([track, track / 2])
    if dtype.startswith("int"):
        stereo *= 30000
    data = wav_bytes(stereo.astype(dtype), 48000) + b"private info"
    (tmp_path / "mix").mkdir()
    (tmp_path / "mix/ab.wav").write_bytes(data)
    result = listen(tmp_path, "mix/ab.wav", 1, 5)
    assert result == listen_bytes(data, 1, 5)
    assert len(result) == 44 + 2 * 22050 * 2 and b"private info" not in result
    rate, audio = wavfile.read(io.BytesIO(result))
    assert rate == 22050 and audio.dtype == np.int16 and audio.ndim == 1
    assert audio[5000] > 0 and audio[30000] == pytest.approx(-2 * audio[5000], abs=2)


def test_pcm24_signed_and_mono():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as dest:
        dest.setnchannels(1)
        dest.setsampwidth(3)
        dest.setframerate(22050)
        dest.writeframes(b"\x00\x00\x40\x00\x00\x80" * 100)
    rate, clip = wavfile.read(io.BytesIO(listen_bytes(stream.getvalue(), 0, 1)))
    assert rate == 22050 and list(clip[:2]) == [14750, -29500]


@pytest.mark.parametrize(
    "start,length", [(0, 26), (1, 1), (-1, 2), (0, 0), (0, np.inf), (True, 0.1)]
)
def test_reject_invalid_windows(start, length):
    with pytest.raises(ValueError):
        listen_bytes(wav_bytes(np.zeros(22050, dtype=np.int16)), start, length)


def test_reject_bad_wave():
    stereo = wav_bytes(np.zeros((100, 2), np.float32))
    for data in (
        b"garbage",
        stereo[:-2],
        wav_bytes(np.full(25, np.nan)),
        wav_bytes(np.ones((25, 3))),
    ):
        with pytest.raises(ValueError):
            listen_bytes(data, 0, 1)


def test_paths_confined_to_regular_files(tmp_path):
    work = tmp_path / "studio"
    work.mkdir()
    secret = tmp_path / "secret.wav"
    secret.write_bytes(wav_bytes(np.ones(500)))
    (work / "outside").symlink_to(tmp_path)
    (work / "link").symlink_to(secret)
    (work / "hard").hardlink_to(secret)
    os.mkfifo(work / "pipe")
    for name in (
        str(secret),
        "../secret.wav",
        "outside/secret.wav",
        "link",
        "hard",
        "pipe",
        "missing",
        "",
        "./",
    ):
        with pytest.raises(ValueError):
            listen(work, name, 0, 1)


def events_bytes(events, capo=0):
    return json.dumps(
        {
            "measures": [dict(start=0, end=1, numerator=4, denominator=4)],
            "events": events,
            "capo": capo,
            "guide": "Use a steady pulse.",
        }
    ).encode()


def test_event_score_replay_and_capo(tmp_path):
    # String 2 rings open at the capo. Re-plucking string 1 releases the old note.
    events = [[1.2, 1, 13, 0.5, 0.5], [1, 1, 4, 1, 0.5], [1, 2, 3, 1, 0.8]]
    (tmp_path / "score.json").write_bytes(events_bytes(events, 3))
    target = tmp_path / "render.wav"
    doc = submit(tmp_path, "score.json", 3, target)
    assert doc.diagnostics.relative_max_fret_span == 0
    assert doc.score.capo == 3 and doc.model_dump(mode="json")["events"] == sorted(
        events
    )
    assert doc.metrics.rms > 0
    replay = tmp_path / "replay.wav"
    render(doc.events, 3, replay)
    assert target.read_bytes() == replay.read_bytes()


@pytest.mark.parametrize(
    "events,reason",
    [
        ([], "silent"),
        ([[0, 2, 4, 0.2, 0]], "silent"),
        ([[0, 2, 1, 0.2, 0.7]], "below capo"),
        ([[0, 1, 2, 0.2, 0.7], [0.004, 1, 4, 0.2, 0.6]], "struck twice"),
        ([[0, 1, 3, 0.4, 0.7], [0, 2, 8, 0.4, 0.6]], "four frets"),
        ([[0, 9, 2, 0.4, 0.7]], r"events\[0\]"),
        ([[0, 1, float("nan"), 0.4, 0.7]], r"events\[0\]"),
    ],
)
def test_failed_submit_preserves_previous_render(tmp_path, events, reason):
    path = tmp_path / "prior.wav"
    path.write_bytes(b"saved")
    with pytest.raises(ValueError, match=reason):
        submit_bytes(events_bytes(events, 2), 1, path)
    assert path.read_bytes() == b"saved"


def test_chart_submission_is_rejected_without_replacing_previous_render(tmp_path):
    score = dict(
        capo=0,
        start=1,
        bar_seconds=2,
        grouping=[2, 2],
        shapes={"Em": "022000"},
        patterns={"p": "B 3 . 12"},
        phrases={"a": "Em -"},
        sections=[["Verse", "p", "a"]],
        guide="Let it ring.",
    )
    output = tmp_path / "chart.wav"
    output.write_bytes(b"saved")
    payload = json.dumps(score).encode()
    with pytest.raises(ValueError, match="timed guitar events"):
        submit_bytes(payload, 5, output)
    assert output.read_bytes() == b"saved"


def test_repeated_wide_grips_are_checked_continuously(tmp_path):
    grips = [
        [time, string, fret, 0.15, 0.7]
        for time in [0, 0.15]
        for string, fret in [(1, 2), (2, 10)]
    ]
    with pytest.raises(ValueError, match="four frets"):
        submit_bytes(events_bytes(grips), 1, tmp_path / "grip.wav")
    with pytest.raises(ValueError, match="capo"):
        submit_bytes(events_bytes(grips, 8), 1, tmp_path / "capo.wav")
