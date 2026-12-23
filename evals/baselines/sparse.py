import hashlib
import io
import wave
from functools import cache

import numpy as np
from scipy import fft, ndimage, signal
from scipy.io import wavfile
from scipy.special import logsumexp

H = 0.05
NOTES = "C C# D D# E F F# G G# A A# B".split()
LABELS = [n + q for n in NOTES for q in ("", "m")] + ["N"]
SMOOTH_CHANNELS = [0, 1, 2, 3, 4, 5, 7, 8]
GLOBAL_CHANNELS = [2, 3, 4, 5]
BLEND = 0.35
PENALTY = 6.0
TRANSITION_WEIGHT = 0.0
SNAP = 0.24
WEIGHT_HASHES = {
    "sparse.npz": "b7b168efb397a94f0550d1f01722c466024c978eaa9b6c6ae0d75d0b8ca00779",
    "transition.npy": "21bd1635095dd6b8516c2a037708bca74515d533ce9091a36a6ae94d55850308",
    "fitted.npy": "ff98373ff545baeb380ddfef879922dda0049521e385f7f8bb2464a49f111a2d",
}


@cache
def weights(folder):
    for name, expected in WEIGHT_HASHES.items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Model weight checksum mismatch: {name}")
    with np.load(folder / "sparse.npz", allow_pickle=False) as data:
        params = [data[f"arr_{i}"] for i in range(9)]
    transition = np.load(folder / "transition.npy", allow_pickle=False)
    fitted = np.load(folder / "fitted.npy", allow_pickle=False)
    return (params, transition, fitted)


def audio(wav):
    sr, x = wavfile.read(io.BytesIO(wav))
    x = x.astype(float) / 2 ** (x.dtype.itemsize * 8 - 1)
    if x.ndim == 2:
        x = x.mean(axis=1)
    if not np.any(x):
        raise ValueError("The selected excerpt is entirely silent after mono mixing")
    return signal.resample_poly(x, 8000, sr)


def _channel(amp, tune, freq, r, pc, frame_count, low, high, power):
    w = amp**power * tune * ((freq >= low) & (freq < high))
    c = np.bincount(12 * r + pc, weights=w, minlength=frame_count * 12).reshape(-1, 12)
    return c / (
        c.sum(axis=1, keepdims=True) + np.quantile(c.sum(axis=1), 0.75) * 0.08 + 1e-10
    )


def extract(wav):
    x = audio(wav)
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x, (1600, 1600)), 3200)[
        200::400
    ]
    mag = np.abs(fft.rfft(frames * np.hanning(3200), n=8192, axis=1))[:, :2049]
    r, b = np.where(
        (mag[:, 1:-1] > mag[:, :-2])
        & (mag[:, 1:-1] >= mag[:, 2:])
        & (mag[:, 1:-1] > mag.max(axis=1, keepdims=True) * 0.006)
    )
    b = b + 1
    left, m, u = np.log(1e-10 + mag[r[:, None], b[:, None] + np.arange(-1, 2)]).T
    freq = (b + 0.5 * (left - u) / (left - 2 * m + u - 1e-10)) * 8000 / 8192
    note = 69 + 12 * np.log2(freq / 440)
    pc = np.rint(note).astype(int) % 12
    amp = mag[r, b]
    tune = np.exp(-0.5 * ((note - np.rint(note)) / 0.24) ** 2)
    return np.stack(
        [
            _channel(amp, tune, freq, r, pc, len(frames), lo, hi, p)
            for lo, hi, p in [
                (40, 120, 1),
                (40, 200, 1),
                (65, 1800, 1),
                (60, 1800, 0.55),
                (120, 500, 0.7),
                (250, 1300, 0.65),
                (500, 1800, 0.6),
                (33, 85, 0.75),
                (85, 160, 0.75),
                (160, 320, 0.75),
                (320, 640, 0.75),
                (640, 1280, 0.75),
            ]
        ],
        axis=1,
    )


def context(x):
    x = np.asarray(x, dtype=np.float32)
    short = ndimage.gaussian_filter1d(x[:, SMOOTH_CHANNELS], 4, axis=0)
    long = ndimage.gaussian_filter1d(x[:, SMOOTH_CHANNELS], 12, axis=0)
    global_ = np.broadcast_to(x.mean(axis=0)[GLOBAL_CHANNELS], (len(x), 4, 12))
    return np.concatenate((x, short, long, global_), axis=1)


def sparse_logits(features, params):
    x = (
        np.stack(
            [
                np.roll(features, -i, axis=2).reshape(len(features), -1)
                for i in range(12)
            ],
            axis=1,
        ).reshape(len(features) * 12, -1)
        * 4
    )
    A, b, B, c, C, d, L, N, e = params
    h = np.maximum(0, x @ A + b)
    j = np.maximum(0, h @ B + c)
    root = (j @ C + d + x @ L).reshape(len(features), 24)
    pooled = j.reshape(len(features), 12, 32).mean(axis=1)
    no_chord = pooled @ N + e[0]
    return np.column_stack((root, no_chord))


def fitted_logits(x, w):
    f = np.concatenate(
        [x, np.broadcast_to(x.mean(axis=0)[[2, 3, 4, 5]], (len(x), 4, 12))], axis=1
    )
    kernel = np.stack(
        [
            np.roll(w[:-1].reshape(-1, 12, 2), i, axis=1).reshape(-1, 2)
            for i in range(12)
        ],
        axis=1,
    )
    return f.reshape(len(x), -1) @ kernel.reshape(-1, 24) + np.tile(w[-1], 12)


def blend_logits(new, old):
    z = new - logsumexp(new, axis=1, keepdims=True)
    base = old - logsumexp(old, axis=1, keepdims=True)
    result = z.copy()
    result[:, :24] = (1 - BLEND) * z[:, :24] + BLEND * base
    return result


def decode(emissions, prior):
    matrix = TRANSITION_WEIGHT * prior - PENALTY
    np.fill_diagonal(matrix, 0)
    back = np.empty((len(emissions), 25), np.uint8)
    v = emissions[0].copy()
    for i in range(1, len(emissions)):
        candidates = v[:, None] + matrix
        back[i] = candidates.argmax(axis=0)
        v = candidates.max(axis=0) + emissions[i]
    path = np.empty(len(emissions), np.int32)
    path[-1] = v.argmax()
    for i in range(len(path) - 1, 0, -1):
        path[i - 1] = back[i, path[i]]
    return path


def events_for(path, duration):
    starts = np.r_[0, 1 + np.flatnonzero(np.diff(path))]
    times = (
        [0.0] + [round(i * H, 5) for i in starts[1:] if i * H < duration] + [duration]
    )
    return [
        dict(start=start, end=end, chord=LABELS[i])
        for i, start, end in zip(
            path[starts[: len(times) - 1]], times[:-1], times[1:], strict=True
        )
    ]


def pulse(wav):
    x = audio(wav)
    f = np.lib.stride_tricks.sliding_window_view(np.pad(x, 256), 512)[::40]
    m = np.abs(fft.rfft(f * np.hanning(512), axis=-1))
    flux = np.maximum(np.diff(np.log1p(m * 15), axis=0, prepend=0), 0).sum(axis=1)
    flux = ndimage.gaussian_filter1d(flux, 1.4)
    flux = np.maximum(flux - ndimage.uniform_filter1d(flux, 61) * 0.65, 0)
    flux = flux / (np.quantile(flux, 0.97) + 1e-06)
    ac = signal.correlate(flux, flux, mode="full")[len(flux) - 1 :]
    lag = np.arange(64, min(161, (len(ac) - 1) // 4 + 1))
    period = lag[
        (ac[lag] + ac[2 * lag] + ac[3 * lag] * 0.7 + ac[4 * lag] * 0.65).argmax()
    ]
    candidates = np.arange(period - 1.5, period + 1.51, 0.05)
    ts = np.arange(len(flux))
    ft = np.exp(2j * np.pi * ts[None, :] / candidates[:, None])
    scores = ft @ flux
    j = np.abs(scores).argmax()
    return (flux, candidates[j], np.angle(scores[j]) / (2 * np.pi))


def snap_events(events, measurements):
    if len(events) < 2:
        return events
    flux, period, phase = measurements
    times = [0.0]
    for event in events[1:]:
        center = event["start"] * 200
        t = np.arange(max(1, int(center - 50)), min(len(flux) - 1, int(center + 51)))
        if not len(t):
            return events
        grid = t / period - phase
        beat = np.exp(-0.5 * ((grid - grid.round()) / 0.05) ** 2)
        curve = (
            np.minimum(flux[t], 1.8) + 0.6 * beat - ((t - center) / (SNAP * 200)) ** 2
        )
        new = float(t[np.argmax(curve)]) * 0.005
        times.append(round(min(event["end"] - 0.025, max(new, times[-1] + 0.025)), 4))
    times.append(events[-1]["end"])
    if any((b <= a for a, b in zip(times, times[1:], strict=False))):
        return events
    return [
        dict(start=a, end=b, chord=e["chord"])
        for a, b, e in zip(times[:-1], times[1:], events, strict=True)
    ]


def predict(wav, weights_dir):
    with wave.open(io.BytesIO(wav)) as f:
        duration = f.getnframes() / f.getframerate()
        if f.getsampwidth() not in (2, 3, 4):
            raise ValueError("Use signed integer PCM16, PCM24 or PCM32 WAV")
    if not 4 <= duration <= 60:
        raise ValueError("Select a 4 to 60 second audio excerpt")
    params, transition, fitted = weights(weights_dir)
    x = extract(wav).astype(np.float32)
    neural = sparse_logits(context(x), params)
    base = fitted_logits(x, fitted)
    logits = blend_logits(neural, base)
    path = decode(logits, transition)
    events = snap_events(events_for(path, duration), pulse(wav))
    assert events[0]["start"] == 0 and events[-1]["end"] == duration
    assert all(event["end"] > event["start"] for event in events)
    assert all(
        (a["end"] == b["start"] for a, b in zip(events, events[1:], strict=False))
    )
    result = dict(v=1, task="chords", events=events)
    return result
