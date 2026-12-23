import io
import wave

import numpy as np
from scipy import fft, ndimage, signal
from scipy.io import wavfile

H = 0.05
NOTES = "C C# D D# E F F# G G# A A# B".split()
labels = [n + q for n in NOTES for q in ("", "m")] + ["N"]


def audio(wav):
    sr, x = wavfile.read(io.BytesIO(wav))
    x = x.astype(float) / 2 ** (x.dtype.itemsize * 8 - 1)
    if x.ndim == 2:
        x = x.mean(axis=1)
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


def features(x, width):
    f = ndimage.gaussian_filter1d(x, width, axis=0) if width else x
    return np.concatenate(
        [f, np.broadcast_to(x.mean(axis=0)[[2, 3, 4, 5]], (len(x), 4, 12))], axis=1
    )


def logits(x, width, w):
    f = features(x, width)
    if w is None:
        z = np.stack(
            [
                f[:, 3, i] * 1.2
                + f[:, 3, (i + j) % 12]
                + f[:, 3, (i + 7) % 12] * 0.85
                + 0.35 * f[:, 1, i]
                for i in range(12)
                for j in (4, 3)
            ],
            axis=1,
        )
        return z * 15
    kernel = np.stack(
        [
            np.roll(w[:-1].reshape(-1, 12, 2), i, axis=1).reshape(-1, 2)
            for i in range(12)
        ],
        axis=1,
    )
    return f.reshape(len(x), -1) @ kernel.reshape(-1, 24) + np.tile(w[-1], 12)


def decode(z, penalty):
    v = z[0].copy()
    back = np.empty(z.shape, dtype=bool)
    prev = np.zeros(len(z), int)
    for t in range(1, len(z)):
        top = v.argmax()
        prev[t] = top
        floor = v[top] - penalty
        back[t] = v < floor
        v = np.maximum(v, floor) + z[t]
    path = np.empty(len(z), int)
    path[-1] = v.argmax()
    for t in range(len(z) - 1, 0, -1):
        path[t - 1] = prev[t] if back[t, path[t]] else path[t]
    return path


def pulse(key):
    x = audio(key)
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
    cand = np.arange(period - 1.5, period + 1.51, 0.05)
    ts = np.arange(len(flux))
    ft = np.exp(2j * np.pi * ts[None, :] / cand[:, None])
    scores = ft @ flux
    j = np.abs(scores).argmax()
    return (flux, cand[j], np.angle(scores[j]) / (2 * np.pi))


def snap(ev, key, strength):
    flux, period, phase = pulse(key)
    times = [0.0]
    for e in ev[1:]:
        center = e["start"] * 200
        t = np.arange(max(1, int(center - 50)), min(len(flux) - 1, int(center + 51)))
        grid = t / period - phase
        beat = np.exp(-0.5 * ((grid - grid.round()) / 0.05) ** 2)
        strength_curve = (
            np.minimum(flux[t], 1.8)
            + 0.6 * beat
            - ((t - center) / (strength * 200)) ** 2
        )
        new = float(t[np.argmax(strength_curve)]) * 0.005
        new = min(e["end"] - 0.025, max(new, times[-1] + 0.025))
        times.append(round(new, 4))
    times.append(ev[-1]["end"])
    return [
        dict(start=s, end=e, chord=x["chord"])
        for s, e, x in zip(times[:-1], times[1:], ev, strict=True)
    ]


def gevents(path, duration, symbols):
    starts = np.r_[0, 1 + np.flatnonzero(np.diff(path))]
    times = (
        [0.0] + [round(i * H, 5) for i in starts[1:] if i * H < duration] + [duration]
    )
    return [
        dict(start=s, end=e, chord=symbols[i])
        for i, s, e in zip(
            path[starts[: len(times) - 1]], times[:-1], times[1:], strict=True
        )
    ]


def predict(wav, weights_path):
    with wave.open(io.BytesIO(wav)) as stream:
        duration = stream.getnframes() / stream.getframerate()
        if stream.getsampwidth() not in (2, 3, 4):
            raise ValueError("Use signed PCM16, PCM24 or PCM32 WAV")
    if not 4 <= duration <= 60:
        raise ValueError("Select a 4 to 60 second crop")
    transfer = np.load(weights_path, allow_pickle=False)
    x = extract(wav)
    path = decode(logits(x, 0, transfer), 15)
    events = snap(gevents(path, duration, labels), wav, 0.24)
    return dict(v=1, task="chords", events=events)
