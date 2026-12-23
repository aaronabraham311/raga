import hashlib
import io
import json
import shutil
import struct
import subprocess
import wave
from unittest.mock import Mock

import numpy as np
import pytest

from runner import arranger
from runner.arrangement import audio
from runner.arrangement.audio import prepare_audio, prepared_metadata
from runner.enums import AudioFormat
from runner.sandbox import CLIP_PATH


def wav_bytes(samples, rate):
    samples = np.asarray(samples, dtype="<i2")
    with io.BytesIO() as stream:
        with wave.open(stream, "wb") as wav:
            wav.setparams(
                (
                    1 if samples.ndim == 1 else samples.shape[1],
                    2,
                    rate,
                    0,
                    "NONE",
                    "not compressed",
                )
            )
            wav.writeframes(samples.tobytes())
        return stream.getvalue()


def tone(rate=44100, seconds=1, *, stereo=False):
    t = np.arange(round(rate * seconds)) / rate
    signal = np.rint(12000 * np.sin(t * 2 * np.pi * 440)).astype("<i2")
    return wav_bytes(np.column_stack((signal, signal // 2)) if stereo else signal, rate)


def pcm(data):
    with wave.open(io.BytesIO(data)) as wav:
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")


def with_tag(data):
    chunk = b"LIST" + struct.pack("<I", 20) + b"INFOISFT\x08\x00\x00\x00secret!\x00"
    body = data[8:36] + chunk + data[36:]
    return b"RIFF" + struct.pack("<I", len(body)) + body


@pytest.fixture
def ffmpeg():
    executable = shutil.which("ffmpeg")
    assert executable, "Install ffmpeg for the real decoder tests"
    return executable


@pytest.fixture
def mp3(tmp_path, ffmpeg):
    def encode(wav):
        path = tmp_path / "tone.mp3"
        subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "wav",
                "-i",
                "pipe:0",
                "-codec:a",
                "libmp3lame",
                "-b:a",
                "128k",
                "-metadata",
                "title=private name",
                str(path),
            ],
            input=wav,
            check=True,
            timeout=20,
        )
        return path.read_bytes()

    return encode


def test_canonical_pcm_preserved_and_metadata_removed():
    original = tone(22050)
    tagged = with_tag(original)
    prepared = prepare_audio(tagged, ffmpeg="not-installed")
    assert prepared.wav == original
    assert prepared.source_sha256 == hashlib.sha256(tagged).hexdigest()
    assert prepared.metadata.sha256 == hashlib.sha256(original).hexdigest()
    assert prepared.source_format is AudioFormat.WAV
    assert prepared.metadata == prepared_metadata(original)
    assert prepare_audio(original).wav == original
    assert b"secret!" not in prepared.wav


@pytest.mark.parametrize("rate", [8000, 44100, 48000, 96000])
@pytest.mark.parametrize("stereo", [False, True])
def test_wav_conversion_preserves_tone_and_level(rate, stereo, ffmpeg):
    prepared = prepare_audio(tone(rate, stereo=stereo), ffmpeg=ffmpeg)
    samples = pcm(prepared.wav).astype(float)
    meta = prepared.metadata
    assert meta.sample_rate == 22050 and meta.channels == 1
    assert meta.duration_seconds == 1 and meta.frame_count == 22050
    assert prepared.source_sample_rate == rate and prepared.source_channels == (
        2 if stereo else 1
    )
    assert np.argmax(np.abs(np.fft.rfft(samples))) == 440
    assert np.max(np.abs(samples)) == pytest.approx(9000 if stereo else 12000, rel=0.02)


@pytest.mark.parametrize("stereo", [False, True])
def test_mp3_gapless_tone_and_timing(mp3, ffmpeg, stereo):
    # Deliberate leading and ending rests around a two-second tone.
    rate = 44100
    signal = pcm(tone(rate, seconds=2))
    signal = np.pad(signal, (rate // 4, rate // 2))
    source = mp3(
        wav_bytes(np.column_stack((signal, signal)) if stereo else signal, rate)
    )
    prepared = prepare_audio(source, ffmpeg=ffmpeg)
    samples = pcm(prepared.wav).astype(float)
    assert prepared.source_format is AudioFormat.MP3
    assert prepared.metadata.duration_seconds == pytest.approx(2.75, abs=1 / 22050)
    assert np.argmax(np.abs(np.fft.rfft(samples[22050:44100]))) == 440
    onset = np.flatnonzero(np.abs(samples) > 3000)[0] / 22050
    assert onset == pytest.approx(0.25, abs=0.003)
    assert b"private name" not in prepared.wav
    for length in (1, 10, 417):
        with pytest.raises(ValueError, match="MP3"):
            prepare_audio(source[:-length], ffmpeg=ffmpeg)


@pytest.mark.parametrize(
    "bad", [b"", b"FLAC", b"RIFF", b"ID3", b"\xff\xfb\x00\x00", b"OggS"]
)
def test_rejects_unsupported_or_invalid_audio(bad):
    with pytest.raises(ValueError):
        prepare_audio(bad)


def test_truncation_partial_frames_and_duplicate_chunks():
    original = tone(22050)
    # Even if RIFF and data lengths are repaired, a partial PCM frame is invalid.
    partial = bytearray(original[:-1])
    struct.pack_into("<I", partial, 4, len(partial) - 8)
    struct.pack_into("<I", partial, 40, len(partial) - 44)
    duplicate = original + b"data\x02\x00\x00\x00\x00\x00"
    duplicate = duplicate[:4] + struct.pack("<I", len(duplicate) - 8) + duplicate[8:]
    for bad in (original[:-1], bytes(partial), duplicate):
        with pytest.raises(ValueError):
            prepare_audio(bad)
        with pytest.raises(ValueError):
            prepared_metadata(bad)


def test_bounds_and_silent_input(monkeypatch, ffmpeg):
    with pytest.raises(ValueError, match="silent"):
        prepare_audio(wav_bytes(np.zeros(22050), 22050))
    # Perfectly opposite channels cancel under the documented downmix policy.
    signal = pcm(tone(22050))
    with pytest.raises(ValueError, match="silent"):
        prepare_audio(
            wav_bytes(np.column_stack((signal, -signal)), 22050), ffmpeg=ffmpeg
        )
    with monkeypatch.context() as patch:
        patch.setattr(audio, "MAX_UPLOAD_BYTES", 100)
        with pytest.raises(ValueError, match="256 MiB"):
            prepare_audio(tone())
    monkeypatch.setattr(audio, "MAX_DURATION", 1)
    with pytest.raises(ValueError, match="15 minutes"):
        prepare_audio(tone(22050, seconds=1.01))
    assert prepare_audio(tone(22050)).metadata.duration_seconds == 1


def test_decoder_failure_timeout_and_missing_binary(monkeypatch):
    original = tone(44100)
    with pytest.raises(RuntimeError, match="FFmpeg"):
        prepare_audio(original, ffmpeg="not-installed")
    monkeypatch.setattr(audio.shutil, "which", lambda _: "/fake/ffmpeg")
    for error, message in (
        (subprocess.TimeoutExpired("ffmpeg", 1), "time limit"),
        (subprocess.CalledProcessError(1, "ffmpeg"), "corrupt"),
    ):
        monkeypatch.setattr(audio.subprocess, "run", Mock(side_effect=error))
        with pytest.raises(ValueError, match=message):
            prepare_audio(original)


def test_prepared_upload_engine_and_invalid_short_circuit(
    tmp_path, monkeypatch, ffmpeg
):
    factory = Mock()
    request = Mock()
    for bad in (
        tone(22050)[:-1],
        with_tag(tone(22050)),
        wav_bytes(np.zeros(22050), 22050),
    ):
        with pytest.raises(ValueError):
            arranger.run_arrangement(
                bad, "test", tmp_path / "invalid", request, create_sandbox=factory
            )
    factory.assert_not_called()
    request.assert_not_called()
    assert not (tmp_path / "invalid").exists()

    uploaded = with_tag(tone(48000, stereo=True))
    prepared = prepare_audio(uploaded, ffmpeg=ffmpeg)
    sandbox = Mock(sandbox_id="test", image_revision="test")
    factory.return_value = sandbox
    score = {
        "measures": [dict(start=0, end=1, numerator=4, denominator=4)],
        "capo": 0,
        "guide": "Let ring",
        "events": [[0.1, 1, 0, 0.2, 0.5]],
    }
    studio = Mock()
    studio.execute.return_value = (0, "", {"submit": "part.json"})
    studio.artifact.return_value = json.dumps(score).encode()
    monkeypatch.setattr(arranger, "ModalStudio", lambda _: studio)
    request.return_value = ("```python\npass\n```", "receipt")
    result = arranger.run_arrangement(
        prepared.wav, "test", tmp_path / "attempt", request, create_sandbox=factory
    )
    sandbox.upload.assert_called_once_with(CLIP_PATH, prepared.wav)
    sandbox.terminate.assert_called_once()
    prompt = request.call_args.args[0]
    assert "Recording 1.000000s 1 channels 22050 Hz PCM16, 22050 frames" in prompt
    assert "secret!" not in prompt
    assert prepared.source_sha256 not in prompt
    assert result["audio_metadata"]["sha256"] == prepared.metadata.sha256
    assert result["audio_metadata"]["frame_count"] == 22050
    assert (tmp_path / "attempt/result/guitar.wav").is_file()


def test_decoded_mp3_limit_and_frame_aligned_truncation(mp3, ffmpeg, monkeypatch):
    blob = mp3(tone(seconds=1.1))
    # Last complete MPEG1/44100/128k frame is 417 or 418 bytes, depending on padding.
    cut = blob[:-417]
    with pytest.raises(ValueError, match="MP3"):
        prepare_audio(cut, ffmpeg=ffmpeg)
    monkeypatch.setattr(audio, "MAX_DURATION", 1)
    with pytest.raises(ValueError, match="15 minutes"):
        prepare_audio(blob, ffmpeg=ffmpeg)


@pytest.mark.parametrize("width", (1, 3, 4))
def test_integer_pcm_widths(width, ffmpeg):
    frame_count = 22050
    samples = np.rint(
        0.4
        * np.sin(np.arange(frame_count) * 2 * np.pi * 440 / 22050)
        * 2 ** (width * 8 - 1)
    ).astype(np.int64)
    if width == 1:
        raw = (samples + 128).astype(np.uint8).tobytes()
    else:
        raw = b"".join(
            int(sample).to_bytes(width, "little", signed=True) for sample in samples
        )
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, width, 22050, frame_count, "NONE", "not compressed"))
        wav.writeframes(raw)
    prepared = prepare_audio(output.getvalue(), ffmpeg=ffmpeg)
    decoded = pcm(prepared.wav).astype(float)
    assert prepared.metadata.frame_count == frame_count
    assert np.argmax(np.abs(np.fft.rfft(decoded))) == 440
    assert np.max(np.abs(decoded)) == pytest.approx(0.4 * 32768, rel=0.02)


def test_wav_resampling_keeps_leading_and_trailing_rest(ffmpeg):
    rate = 48000
    signal = pcm(tone(rate))
    signal = np.pad(signal, (12000, 24000))
    converted = prepare_audio(wav_bytes(signal, rate), ffmpeg=ffmpeg)
    samples = pcm(converted.wav).astype(float)
    active = np.flatnonzero(np.abs(samples) > 3000)
    assert active[0] / 22050 == pytest.approx(0.25, abs=0.002)
    assert active[-1] / 22050 == pytest.approx(1.25, abs=0.002)
    assert converted.metadata.duration_seconds == pytest.approx(1.75, abs=1 / 22050)
