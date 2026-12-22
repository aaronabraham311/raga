import io
import json
import os
import stat
import tempfile
import wave
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

from .free_render import render
from .picked_guitar import RATE
from .score_render import compile_score

MAX_WAV_BYTES = 320 * 1024**2
MAX_SCORE_BYTES = 4 * 1024**2


@contextmanager
def _workspace_file(workspace, path, limit):
    # Traverse via directory descriptors so a path swap cannot bypass a link check.
    if not isinstance(path, str) or not Path(path).parts or "\x00" in path:
        raise ValueError("Expected a relative workspace filename")
    name = Path(path)
    if name.is_absolute() or ".." in name.parts:
        raise ValueError("Expected a relative workspace filename")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    directory = os.open(workspace, flags | os.O_DIRECTORY)
    try:
        for component in name.parts[:-1]:
            child = os.open(component, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        handle = os.open(name.name, flags, dir_fd=directory)
    except OSError as exc:
        raise ValueError(
            "Cannot read workspace file. Check filename and avoid links."
        ) from exc
    finally:
        os.close(directory)
    with os.fdopen(handle, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Expected a regular file without links")
        if not 0 < info.st_size <= limit:
            raise ValueError(f"Expected 1..{limit} bytes")
        yield stream


def _decode(wav, start, duration):
    rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
    if channels not in (1, 2) or not 8000 <= rate <= 96000:
        raise ValueError("Expected mono/stereo WAV, 8000..96000 Hz")
    floating = wav.getformat() == wave.WAVE_FORMAT_IEEE_FLOAT
    if width not in ((4, 8) if floating else (1, 2, 3, 4)):
        raise ValueError("Use 8/16/24/32-bit PCM or 32/64-bit float WAV")
    first = round(start * rate)
    count = min(round(duration * rate), wav.getnframes() - first)
    if count < 1:
        raise ValueError(
            f"No audio in range. File duration {wav.getnframes() / rate:.4f}s"
        )
    wav.setpos(first)
    raw = wav.readframes(count)
    if len(raw) != count * channels * width:
        raise ValueError("Truncated WAV data")
    if width == 3:
        # Left-align little-endian signed 24-bit PCM in a 32-bit container.
        padded = np.zeros((count * channels, 4), dtype=np.uint8)
        padded[:, 1:] = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        samples = padded.view("<i4").ravel().astype(float) / 2**31
    elif floating:
        samples = np.frombuffer(raw, f"<f{width}").astype(float)
        if not np.isfinite(samples).all() or np.max(np.abs(samples)) > 1e20:
            raise ValueError("Invalid floating point WAV samples")
    elif width == 1:
        samples = (np.frombuffer(raw, np.uint8).astype(float) - 128) / 128
    else:
        samples = np.frombuffer(raw, f"<i{width}").astype(float) / 2 ** (width * 8 - 1)
    mono = samples.reshape(count, channels).mean(axis=1)
    return resample_poly(mono, RATE, rate)[: round(duration * RATE)]


def _packet(stream, start, duration):
    if not (
        type(start) in (int, float)
        and 0 <= start <= 2**32
        and type(duration) in (int, float)
        and 1 / RATE <= duration <= 25
    ):
        raise ValueError("Use start >= 0 and 0 < duration <= 25 seconds")
    try:
        with wave.open(stream, "rb") as wav:
            samples = _decode(wav, start, duration)
    except (wave.Error, EOFError, OSError, RuntimeError) as exc:
        raise ValueError("Unreadable WAV. Use uncompressed PCM or float WAV.") from exc
    # Apply one gain across the entire packet, including any A/B comparisons.
    pcm = np.rint(samples * (29500 / max(0.01, np.max(np.abs(samples))))).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as dest:
        dest.setnchannels(1)
        dest.setsampwidth(2)
        dest.setframerate(RATE)
        dest.writeframes(pcm.tobytes())
    return out.getvalue()


def listen(workspace: Path, path: str, start: float, duration: float) -> bytes:
    """Return a short, metadata-free mono PCM16 passage, clipped to EOF."""
    with _workspace_file(workspace, path, MAX_WAV_BYTES) as source:
        return _packet(source, start, duration)


def listen_bytes(data: bytes, start: float, duration: float) -> bytes:
    if len(data) > MAX_WAV_BYTES:
        raise ValueError("WAV too large")
    return _packet(io.BytesIO(data), start, duration)


def _reach(events, capo, duration):
    # The renderer damps the old note on each new pluck of the same string.
    changes = []
    last = {}
    for i, (t, string, fret, length, velocity) in enumerate(events):
        if fret < capo:
            raise ValueError(
                f"Fret {fret} below capo {capo} at {t:.4f}s. Use absolute frets."
            )
        if string in last and t - last[string] < 0.005 - 1e-8:
            raise ValueError(f"String {string} struck twice within 5 ms at {t:.4f}s")
        last[string] = t
        changes.append((t, 1, i, string, fret if velocity else capo))
        changes.append((min(duration, t + length), 0, i, string, fret))
    active = {}
    widest = 0
    previous = 0
    wide_duration = 0
    for t, on, i, string, fret in sorted(changes):
        if t - previous > 1e-7:
            frets = [f for _, f in active.values() if f > capo]
            span = max(frets) - min(frets) if frets else 0
            widest = max(widest, span)
            wide_duration = wide_duration + (t - previous) if span > 4 else 0
            if wide_duration > 0.25 + 1e-8:
                raise ValueError(
                    f"Fretted span exceeds four frets for >250 ms from {t - wide_duration:.3f}s. Shorten ringing notes or revoice."
                )
        if on:
            active[string] = i, fret
        elif active.get(string, (None,))[0] == i:
            del active[string]
        previous = t
    return widest


def _compile(score, duration):
    if not isinstance(score, dict):
        raise ValueError("Expected a score object")
    if "events" in score:
        if score.keys() - {"events", "capo", "guide"}:
            raise ValueError("Event scores take only events, capo and guide")
        events = score.pop("events")
        capo = score.setdefault("capo", 0)
        if type(capo) is not int or not 0 <= capo <= 7:
            raise ValueError("Expected integer capo 0..7")
        if not isinstance(score.get("guide"), str) or not score["guide"].strip():
            raise ValueError("Supply a short playing guide")
        return events, {}
    events, diag = compile_score(score, duration)
    if abs(diag["end_s"] - duration) > max(5, score["bar_seconds"] * 1.6):
        raise ValueError(
            f"Score has {diag['bars']} bars ending at {diag['end_s']:.3f}s, expected {duration:.3f}s. Include any final rests."
        )
    return events, diag


def submit_bytes(data: bytes, duration: float, destination: Path) -> dict:
    """Validate a score and publish its deterministic render only on success."""
    if len(data) > MAX_SCORE_BYTES:
        raise ValueError("Score too large")
    try:
        score = json.loads(data)
        events, diag = _compile(score, duration)
    except (RecursionError, TypeError, OverflowError) as exc:
        raise ValueError("Malformed score. Check JSON types and nesting.") from exc
    destination = Path(destination)
    destination.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        output = Path(tmp) / "guitar.wav"
        metrics = render(events, duration, output)
        if metrics["invalid_notes"]:
            raise ValueError(
                f"Invalid zero-based event indices {metrics['invalid_indices']}. Check start, string 1..6, absolute fret 0..24, length .005..30, velocity 0..1."
            )
        if metrics["rms"] < 0.0001:
            raise ValueError("Empty or silent guitar")
        events.sort()
        diag["relative_max_fret_span"] = _reach(events, score["capo"], duration)
        output.replace(destination)
    return dict(score=score, events=events, diagnostics=diag, metrics=metrics)


def submit(workspace: Path, path: str, duration: float, destination: Path) -> dict:
    """Read a sandbox JSON file and render to a trusted host destination."""
    with _workspace_file(workspace, path, MAX_SCORE_BYTES) as source:
        return submit_bytes(source.read(MAX_SCORE_BYTES + 1), duration, destination)


def _with_controls(code, path):
    # These functions run inside the isolated interpreter. The host treats
    # their single result as untrusted data and validates it like any tool call.
    return f"""def _studio_control(**request):
    import json
    with open({path!r}, "w") as output:
        json.dump(request, output, allow_nan=False)
def listen(path, start=0, duration=20):
    _studio_control(listen=[path,start,duration])
def submit(path):
    _studio_control(submit=path)
exec(compile({code!r}, "<program>", "exec"))
"""
