import io
import math

import numpy as np
from scipy import ndimage, signal
from scipy.io import wavfile

NOTES = np.array("C C# D D# E F F# G G# A A# B".split())
LABELS = [f"{n}{q}" for n in NOTES for q in ("", "m")]
TEMPLATES = np.array(
    [
        [float(i in {(r + d) % 12 for d in intervals}) for i in range(12)]
        for r in range(12)
        for intervals in ((0, 4, 7), (0, 3, 7))
    ]
)
ROOTS = np.repeat(np.arange(12), 2)


def predict(wav):
    start = 0.0
    duration = None
    alternatives = False
    rate, raw = wavfile.read(io.BytesIO(wav))
    scale = 2 ** (8 * raw.dtype.itemsize - 1)
    if raw.ndim == 2:
        raw = raw.astype(float).mean(axis=1)
    x = raw.astype(float) / scale
    i0 = int(round(start * rate))
    i1 = len(x) if duration is None else min(len(x), i0 + int(duration * rate))
    if i0 < 0 or i0 >= len(x) or i1 - i0 < 4 * rate:
        raise ValueError("crop must contain at least 4 seconds")
    x = signal.resample_poly(x[i0:i1], 8000, rate)
    dur = len(x) / 8000
    nfft, hop = (4096, 800)
    _, times, z = signal.stft(
        x, 8000, nperseg=nfft, noverlap=nfft - hop, boundary="zeros"
    )
    mag = np.abs(z)
    freq = np.arange(len(mag)) * 8000 / nfft
    peaks = (mag[1:-1] > mag[:-2]) & (mag[1:-1] >= mag[2:])
    peaks = np.pad(peaks, ((1, 1), (0, 0)))
    bins, frames = np.where(
        peaks
        & (freq[:, None] >= 35)
        & (freq[:, None] <= 2000)
        & (mag > mag.max(axis=0)[None, :] * 0.012)
    )
    hz = freq[bins]
    amp = mag[bins, frames]
    midi = np.rint(69 + 12 * np.log2(hz / 440)).astype(int)
    pc = midi % 12
    low = np.bincount(
        12 * frames + pc, weights=amp * (hz < 220), minlength=len(times) * 12
    ).reshape(-1, 12)
    high = np.bincount(
        12 * frames + pc,
        weights=amp * ((hz >= 65) & (hz <= 1800)),
        minlength=len(times) * 12,
    ).reshape(-1, 12)
    low = ndimage.gaussian_filter1d(low, 0.7, axis=0)
    high = ndimage.gaussian_filter1d(high, 0.7, axis=0)
    hn = high / (np.linalg.norm(high, axis=1, keepdims=True) + 1e-09)
    ln = low / (np.linalg.norm(low, axis=1, keepdims=True) + 1e-09)
    hs = hn @ TEMPLATES.T / math.sqrt(3)
    scores = hs + 0.22 * ln[:, ROOTS]
    scores = ndimage.gaussian_filter1d(scores, 0.8, axis=0)
    penalty = 0.12
    v = scores[0].copy()
    back = np.zeros(scores.shape, dtype=np.int16)
    for t in range(1, len(scores)):
        q = v[:, None] - penalty * (1 - np.eye(len(LABELS)))
        back[t] = q.argmax(axis=0)
        v = q.max(axis=0) + scores[t]
    path = np.zeros(len(scores), dtype=int)
    path[-1] = v.argmax()
    for t in range(len(path) - 1, 0, -1):
        path[t - 1] = back[t, path[t]]
    cuts = np.r_[0, np.flatnonzero(np.diff(path)) + 1, len(path)]
    out = []
    for a, b in zip(cuts[:-1], cuts[1:], strict=True):
        k = path[a]
        mean = scores[a:b].mean(axis=0)
        order = np.argsort(mean)[::-1]
        alt = int(next(j for j in order if j != k))
        margin = max(0.0, float(mean[k] - mean[alt]))
        event = {
            "start": round(max(0.0, float(times[a])), 3),
            "end": round(min(dur, float(times[min(b, len(times) - 1)])), 3),
            "chord": LABELS[k],
            "confidence": round(float(1 - math.exp(-4 * max(0.0, mean[k]))), 3),
        }
        if alternatives:
            event["alternative"] = {
                "chord": LABELS[alt],
                "confidence": round(float(1 - math.exp(-4 * max(0.0, mean[alt]))), 3),
                "margin": round(margin, 3),
            }
        if out and out[-1]["chord"] == event["chord"]:
            out[-1]["end"] = event["end"]
        else:
            out.append(event)
    out[0]["start"] = 0.0
    out[-1]["end"] = round(dur, 3)
    return {
        "task": "chords",
        "crop_start": start,
        "duration": round(dur, 3),
        "events": out,
    }
