import io
import wave
from collections.abc import Callable

import numpy as np

from runner.listening_tools import _crop, _number, _samples


def _params(wav: bytes):
    with wave.open(io.BytesIO(wav)) as audio:
        return audio.getparams()


def _format_matches(a, b) -> bool:
    return (a.nchannels, a.sampwidth, a.framerate, a.comptype) == (
        b.nchannels,
        b.sampwidth,
        b.framerate,
        b.comptype,
    )


def _check_clock(wav: bytes, source_params) -> None:
    params = _params(wav)
    if (params.framerate, params.nframes) != (
        source_params.framerate,
        source_params.nframes,
    ):
        raise ValueError(
            "Audition guide must preserve the source sample rate and frame count"
        )


def _frames(wav: bytes, target, *, clean: bool = False) -> bytes:
    with wave.open(io.BytesIO(wav)) as audio:
        params = audio.getparams()
        raw = audio.readframes(params.nframes)
    if (
        params.nframes != target.nframes
        or len(raw) != params.nframes * params.sampwidth * params.nchannels
    ):
        raise ValueError("Audition passages must have matching, complete PCM frames")
    if _format_matches(params, target):
        return raw
    if not clean or target.sampwidth != 2 or params.framerate != target.framerate:
        raise ValueError("Audition guides must have matching PCM formats")
    # The standard overlay outputs mono PCM16. Match the clean control to
    # that format with the same channel average, without changing its clock.
    _, samples = _samples(wav)
    if target.nchannels == 1:
        samples = samples.mean(axis=1, keepdims=True)
    elif samples.shape[1] == 1:
        samples = np.repeat(samples, target.nchannels, axis=1)
    elif target.nchannels != samples.shape[1]:
        raise ValueError("Cannot align clean source and guide channel counts")
    return np.rint(np.clip(samples, -1, 32767 / 32768) * 32768).astype("<i2").tobytes()


def audition(
    wav: bytes,
    original: list[dict],
    current: list[dict],
    check: dict,
    *,
    overlay: Callable[[bytes, list[dict]], bytes],
) -> tuple[str, bytes]:
    """Return two source-aligned sound checks as A, silence, then B.

    Keep full-source guide rendering so a crop inside a chord can retain the
    original strum, sustain, and mix gain rather than restart at the crop edge.
    """
    if not isinstance(check, dict):
        raise ValueError("Audition check must be a JSON object")
    start, end = _number(check, "start"), _number(check, "end")
    clean, origin, limit = _crop(wav, start, end)
    source_params = _params(wav)
    identical = original == current
    if identical:
        a = clean
        a_label = "clean source"
    else:
        first = overlay(wav, original)
        _check_clock(first, source_params)
        a, _, _ = _crop(first, origin, limit)
        a_label = "source mixed with original chart guide"
    second = overlay(wav, current)
    _check_clock(second, source_params)
    b, _, _ = _crop(second, origin, limit)
    target = _params(b)
    a_frames = _frames(a, target, clean=identical)
    b_frames = _frames(b, target)
    gap_frames = round(target.framerate * 0.5)
    silent_sample = b"\x80" if target.sampwidth == 1 else b"\0" * target.sampwidth
    gap = silent_sample * target.nchannels * gap_frames
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams(target)
        audio.writeframes(a_frames + gap + b_frames)
    length = target.nframes / target.framerate
    b_start = length + gap_frames / target.framerate
    description = (
        f"A/B audition of the same original recording passage {origin:.5f}–{limit:.5f}s. "
        f"A ({0:.5f}–{length:.5f}s in playback): {a_label}. "
        f"Then {gap_frames / target.framerate:.3f}s silence. "
        f"B ({b_start:.5f}–{b_start + length:.5f}s in playback): source mixed with current chart guide. "
        f"For either A or B, the passage starts at original time {origin:.5f}s; use that clock for chord changes. "
        "Synthetic notes are supplied by the proposed charts. Listen for clashes or poor timing against the source."
    )
    return description, output.getvalue()
