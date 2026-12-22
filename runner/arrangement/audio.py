import hashlib
import io
import os
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

from runner.enums import AudioFormat

from .picked_guitar import RATE
from .schemas import AudioMetadata, PreparedAudio

MAX_DURATION = 900
MAX_UPLOAD_BYTES = 256 * 1024**2
DECODE_TIMEOUT = 60


def _check_size(data: bytes) -> None:
    if not 0 < len(data) <= MAX_UPLOAD_BYTES:
        raise ValueError("Audio upload must be nonempty and at most 256 MiB")


def _wav_pcm(data: bytes) -> tuple[int, int, int, memoryview]:
    """Check the entire RIFF and frame boundaries, not just declared duration."""
    if (
        len(data) < 12
        or data[:4] != b"RIFF"
        or data[8:12] != b"WAVE"
        or int.from_bytes(data[4:8], "little") != len(data) - 8
    ):
        raise ValueError("Invalid or truncated RIFF WAV")
    fmt = None
    pcm = None
    offset = 12
    view = memoryview(data)
    chunks = 0
    while offset < len(data):
        chunks += 1
        if chunks > 4096:
            raise ValueError("WAV has too many chunks")
        if offset + 8 > len(data):
            raise ValueError("Truncated WAV chunk header")
        kind, size = struct.unpack_from("<4sI", data, offset)
        start = offset + 8
        end = start + size
        if end > len(data):
            raise ValueError("Truncated WAV chunk")
        if kind == b"fmt ":
            if fmt is not None or size < 16:
                raise ValueError("Invalid WAV format chunk")
            code, channels, rate, byte_rate, align, bits = struct.unpack_from(
                "<HHIIHH", data, start
            )
            # Standard integral PCM, including extensible PCM with full valid bits.
            extensible_pcm = (
                code == 0xFFFE
                and size >= 40
                and struct.unpack_from("<HH", data, start + 16) == (22, bits)
                and data[start + 24 : start + 40]
                == bytes.fromhex("0100000000001000800000aa00389b71")
            )
            if (
                (code != 1 and not extensible_pcm)
                or channels not in (1, 2)
                or not 8000 <= rate <= 96000
                or bits not in (8, 16, 24, 32)
                or align != channels * (bits // 8)
                or byte_rate != rate * align
            ):
                raise ValueError("Use mono/stereo integer PCM WAV, 8–96 kHz")
            fmt = (rate, channels, bits // 8)
        elif kind == b"data":
            if pcm is not None or fmt is None:
                raise ValueError("WAV must contain one data chunk after its format")
            pcm = view[start:end]
        # Some PCM writers omit the pad after a final odd-sized data chunk.
        offset = end + (size % 2 if end < len(data) else 0)
    if offset != len(data) or fmt is None or pcm is None:
        raise ValueError("Incomplete WAV")
    rate, channels, width = fmt
    if not pcm or len(pcm) % (channels * width):
        raise ValueError("WAV contains empty or partial sample frames")
    if len(pcm) // (channels * width) > rate * MAX_DURATION:
        raise ValueError("Use a recording of at most 15 minutes")
    return rate, channels, width, pcm


def _mp3_info(data: bytes) -> tuple[int, int, float]:
    """Validate complete indexed MPEG Layer III frames, excluding ID3 tags."""
    offset = 0
    end = len(data)
    if data.startswith(b"ID3"):
        if end < 10 or data[3] not in (2, 3, 4) or any(b & 128 for b in data[6:10]):
            raise ValueError("Invalid MP3 ID3 header")
        size = 0
        for byte in data[6:10]:
            size = (size << 7) | byte
        offset = 10 + size + (10 if data[3] == 4 and data[5] & 16 else 0)
    if end >= 128 and data[end - 128 : end - 125] == b"TAG":
        end -= 128
    rate = channels = samples = count = 0
    declared_frames = None
    while offset < end:
        if end - offset < 4:
            raise ValueError("Truncated MP3 frame")
        header = int.from_bytes(data[offset : offset + 4], "big")
        version, layer = (header >> 19) & 3, (header >> 17) & 3
        bitrate_index, rate_index = (header >> 12) & 15, (header >> 10) & 3
        if (
            header >> 21 != 0x7FF
            or version == 1
            or layer != 1
            or bitrate_index in (0, 15)
            or rate_index == 3
        ):
            raise ValueError("Invalid MP3 frame; use indexed MPEG Layer III audio")
        mpeg1 = version == 3
        divisor = 1 if mpeg1 else (2 if version == 2 else 4)
        frame_rate = (44100, 48000, 32000)[rate_index] // divisor
        frame_channels = 1 if (header >> 6) & 3 == 3 else 2
        bitrates = (
            (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
            if mpeg1
            else (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
        )
        length = (144000 if mpeg1 else 72000) * bitrates[bitrate_index] // frame_rate
        length += (header >> 9) & 1
        if offset + length > end:
            raise ValueError("Truncated MP3 frame")
        if count == 0:
            rate, channels = frame_rate, frame_channels
            side_info = (
                (17 if channels == 1 else 32) if mpeg1 else (9 if channels == 1 else 17)
            )
            xing = offset + 4 + (0 if (header >> 16) & 1 else 2) + side_info
            if xing + 12 <= offset + length and data[xing : xing + 4] in (
                b"Xing",
                b"Info",
            ):
                if int.from_bytes(data[xing + 4 : xing + 8], "big") & 1:
                    declared_frames = int.from_bytes(data[xing + 8 : xing + 12], "big")
        elif (frame_rate, frame_channels) != (rate, channels):
            raise ValueError("MP3 changes sample rate or channel count")
        samples += 1152 if mpeg1 else 576
        count += 1
        offset += length
        # Allow encoder delay, metadata frame and padding; enforce decoded length too.
        if samples > rate * (MAX_DURATION + 0.25):
            raise ValueError("Use a recording of at most 15 minutes")
    if not count or offset != end:
        raise ValueError("MP3 contains no complete audio frames")
    if declared_frames is not None and declared_frames != count - 1:
        raise ValueError("MP3 frame count disagrees with its Xing/Info header")
    return rate, channels, samples / rate


def _decode(data: bytes, kind: AudioFormat, channels: int, ffmpeg: str) -> bytes:
    executable = shutil.which(ffmpeg)
    if executable is None:
        raise RuntimeError("FFmpeg is required for MP3 or WAV conversion")
    with tempfile.TemporaryDirectory(prefix="raga-audio-") as directory:
        source = Path(directory) / "source"
        source.write_bytes(data)
        command = [
            executable,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-xerror",
            "-max_alloc",
            str(64 * 1024**2),
            "-filter_threads",
            "1",
            "-threads",
            "1",
            "-err_detect",
            "explode",
            "-protocol_whitelist",
            "file,pipe",
            "-f",
            kind.value,
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
        ]
        if channels == 2:
            command += ["-af", "pan=mono|c0=0.5*c0+0.5*c1"]
        # Cap output slightly beyond the limit, so an overlong stream is rejected,
        # not silently cropped. Raw PCM has no decoder-supplied metadata.
        command += [
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-t",
            str(MAX_DURATION + 0.1),
            "-c:a",
            "pcm_s16le",
            "-f",
            "s16le",
            "pipe:1",
        ]
        try:
            result = subprocess.run(
                command,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=DECODE_TIMEOUT,
                env={"PATH": os.defpath},
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Audio decoding exceeded the time limit") from exc
        except subprocess.CalledProcessError as exc:
            raise ValueError("Unreadable or corrupt audio") from exc
    return result.stdout


def prepared_metadata(data: bytes) -> AudioMetadata:
    _check_size(data)
    rate, channels, width, pcm = _wav_pcm(data)
    if channels != 1 or width != 2:
        raise ValueError("Prepare mono PCM16 input")
    # The studio boundary accepts only the metadata-free WAV emitted by preparation
    # (or equivalent trusted PCM). Do not stage ancillary tags in the model sandbox.
    if (
        len(data) != 44 + len(pcm)
        or data[12:20] != b"fmt \x10\x00\x00\x00"
        or data[36:40] != b"data"
    ):
        raise ValueError("Use prepare_audio to remove WAV metadata before arranging")
    frames = len(pcm) // 2
    return AudioMetadata(
        sha256=hashlib.sha256(data).hexdigest(),
        sample_rate=rate,
        channels=channels,
        frame_count=frames,
        duration_seconds=frames / rate,
    )


def prepare_audio(data: bytes, *, ffmpeg: str = "ffmpeg") -> PreparedAudio:
    """Prepare one local upload; only the returned WAV goes to the studio."""
    _check_size(data)
    if data.startswith(b"RIFF"):
        kind = AudioFormat.WAV
        rate, channels, width, raw = _wav_pcm(data)
        expected_duration = len(raw) / (rate * channels * width)
        pcm = (
            raw.tobytes()
            if (rate, channels, width) == (RATE, 1, 2)
            else _decode(data, kind, channels, ffmpeg)
        )
        tolerance = 1 / RATE
    elif data.startswith(b"ID3") or (
        len(data) >= 2 and data[0] == 255 and data[1] & 224 == 224
    ):
        kind = AudioFormat.MP3
        rate, channels, expected_duration = _mp3_info(data)
        pcm = _decode(data, kind, channels, ffmpeg)
        tolerance = 0.25  # MPEG frame padding and decoder gapless trimming.
    else:
        raise ValueError("Unsupported audio; upload WAV or MP3")
    if not pcm or len(pcm) % 2:
        raise ValueError("Audio decoder returned no complete sample frames")
    frames = len(pcm) // 2
    if frames > RATE * MAX_DURATION:
        raise ValueError("Use a recording of at most 15 minutes")
    if abs(frames / RATE - expected_duration) > tolerance:
        raise ValueError("Decoded audio duration differs from the source")
    if not any(pcm):
        raise ValueError("Recording is silent after downmixing")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setparams((1, 2, RATE, frames, "NONE", "not compressed"))
        output.writeframes(pcm)
    wav = buffer.getvalue()
    return PreparedAudio(
        source_sha256=hashlib.sha256(data).hexdigest(),
        source_format=kind,
        source_sample_rate=rate,
        source_channels=channels,
        wav=wav,
        metadata=prepared_metadata(wav),
    )
