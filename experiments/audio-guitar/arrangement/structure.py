import json
from pathlib import Path

import numpy as np
from scipy import ndimage, signal
from scipy.io import wavfile

BASE = Path("experiments/audio-guitar/artifacts/audio")
CHARTS = Path("runs/selective-songs/charts")
OUT = Path("runs/arrange/structure")
NAMES = "C C# D D# E F F# G G# A A# B".split()


def analyze(slug):
    sr, wave = wavfile.read(BASE / f"{slug}.wav")
    wave = wave.astype(np.float32)
    if wave.ndim > 1:
        wave = wave.mean(axis=1)
    wave /= max(np.max(np.abs(wave)), 1)
    sr2 = 11025
    wave = signal.resample_poly(wave, sr2, sr)
    hop = 110
    _, times, spec = signal.stft(wave, sr2, nperseg=2048, noverlap=2048 - hop)
    amp = np.abs(spec)
    freqs = np.arange(len(amp)) * sr2 / 2048
    bands = [(40, 160), (160, 400), (400, 900), (900, 2200), (2200, 5000)]
    power = np.array(
        [
            np.sqrt(np.mean(amp[(freqs >= a) & (freqs < b)] ** 2, axis=0))
            for a, b in bands
        ]
    )
    norm = np.maximum(np.percentile(power, 90, axis=1), 1e-8)
    flux = np.maximum(np.diff(np.log1p(power / norm[:, None] * 12), prepend=0), 0)
    flux -= np.minimum(flux, ndimage.median_filter(flux, size=(1, 31)))
    flux /= np.maximum(np.percentile(flux, 95, axis=1)[:, None], 1e-7)
    onset = np.mean(np.minimum(flux, 4), axis=0)
    dt = hop / sr2
    ac = signal.correlate(onset - onset.mean(), onset - onset.mean(), mode="full")[
        len(onset) - 1 :
    ]
    ac /= np.maximum(ac[0], 1e-8)
    candidates = np.arange(17, 48, 0.04)

    def autoc(lags):
        return np.interp(lags, np.arange(len(ac)), ac)

    eighth_scores = (
        autoc(candidates)
        + 0.7 * autoc(2 * candidates)
        + 0.4 * autoc(3 * candidates)
        + 0.3 * autoc(4 * candidates)
    )
    events = json.loads((CHARTS / f"{slug}.json").read_text())["events"]
    changes = np.array([e["start"] for e in events if e["chord"] != "N"])
    # Candidate metric grids use chord-boundary consistency alongside onset periodicity.
    trials = []
    # Include distinct periodicity modes so that a dense cluster around one
    # subdivision does not suppress the alternative meter.
    peaks, _ = signal.find_peaks(eighth_scores, distance=35)
    modes = sorted(peaks, key=lambda i: eighth_scores[i], reverse=True)[:10]
    indices = sorted(
        {
            i
            for mode in modes
            for i in range(max(0, mode - 25), min(len(candidates), mode + 26), 3)
        }
    )
    for p in candidates[indices]:
        for grouping in ([3, 2, 2], [2, 2, 2, 2]):
            total = sum(grouping)
            period = p * total
            phase = np.arange(0, period, 1.5)
            raw = np.zeros(len(phase))
            smooth = ndimage.gaussian_filter1d(onset, 4)
            grid = (
                phase[:, None] + period * np.arange(0, len(onset) / period + 1)[None, :]
            )
            chord = np.zeros(len(phase))
            for offset in np.cumsum([0] + grouping)[:-1]:
                raw += np.mean(
                    np.interp(grid + p * offset, np.arange(len(onset)), smooth), axis=1
                )
                distance = (
                    changes[None, :] / dt - phase[:, None] - p * offset + period / 2
                ) % period - period / 2
                chord += np.mean(np.exp(-0.5 * (distance / 8) ** 2), axis=1)
            strength = raw / len(grouping) / np.mean(onset)
            tempo = 60 / (2 * p * dt)
            prior = -0.24 * (np.log2(tempo / 112) / 0.5) ** 2
            downbeat = np.mean(
                np.interp(
                    grid, np.arange(len(onset)), ndimage.gaussian_filter1d(flux[0], 4)
                ),
                axis=1,
            ) / max(flux[0].mean(), 1e-6)
            result = (
                0.8 * strength
                + 0.85 * chord
                + 1.5 * autoc(period)
                + 0.6 * autoc(2 * period)
                + 0.3 * eighth_scores[np.argmin(abs(candidates - p))]
                + 0.12 * downbeat
                + prior
            )
            best = np.argmax(result)
            trials.append((float(result[best]), float(p), grouping, float(phase[best])))
    score, p, grouping, phase = max(trials)
    eighth = p * dt
    bar = eighth * sum(grouping)
    first = phase * dt
    beats, bars = [], []
    starts = np.arange(first, times[-1], bar)
    # Smooth local timing offsets, tracking rhythmic drift without allowing jumps.
    offsets = np.arange(-min(0.12, eighth * 0.6), min(0.12, eighth * 0.6) + 0.005, 0.01)
    relative = np.cumsum([0] + grouping)[:-1] * eighth
    local_scores = np.zeros((len(starts), len(offsets)))
    smoothed = ndimage.gaussian_filter1d(onset, 3)
    for relative_time in relative:
        local_scores += np.interp(
            starts[:, None] + relative_time + offsets[None, :], times, smoothed
        )
    local_scores = ndimage.gaussian_filter1d(local_scores, 2, axis=0)
    correction = ndimage.gaussian_filter1d(offsets[local_scores.argmax(axis=1)], 2)
    starts = np.maximum(starts + correction, 0)
    for start in starts:
        bars.append(float(start))
        for offset in np.cumsum([0] + grouping)[:-1]:
            t = start + offset * eighth
            if t < times[-1]:
                beats.append(float(t))
    energy = np.sqrt(np.mean(power**2, axis=0))
    energy /= max(np.percentile(energy, 95), 1e-8)
    lead = np.sum(power[2:4], axis=0) / np.maximum(power.sum(axis=0), 1e-8)
    # Chroma and temporal features summarize the acoustic arrangement.
    chroma = np.zeros((12, len(times)))
    good = (freqs >= 75) & (freqs <= 2100)
    pitchclasses = np.round(69 + 12 * np.log2(freqs[good] / 440)).astype(int) % 12
    for pc in range(12):
        chroma[pc] = np.sum(amp[good][pitchclasses == pc], axis=0)
    chroma /= np.maximum(chroma.sum(axis=0), 1e-8)
    profile = chroma.mean(axis=1)
    major = np.array(
        [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
    )
    minor = np.array(
        [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
    )
    key = max(
        (np.corrcoef(profile, np.roll(pattern, root))[0, 1], NAMES[root] + suffix)
        for root in range(12)
        for pattern, suffix in [(major, ""), (minor, "m")]
    )[1]
    # Section lengths adapt to novelty on a two-bar grid.
    edges = np.r_[0, starts[2::2], times[-1]]
    feats = []
    for a, b in zip(edges[:-1], edges[1:], strict=True):
        mask = (times >= a) & (times < b)
        feats.append(
            np.r_[
                power[:, mask].mean(axis=1) / norm,
                2 * chroma[:, mask].mean(axis=1),
                energy[mask].mean(),
                lead[mask].mean(),
            ]
        )
    feat = np.array(feats)
    novelty = np.linalg.norm(np.diff(feat, axis=0), axis=1)
    peaks, _ = signal.find_peaks(
        novelty, prominence=np.percentile(novelty, 50), distance=3
    )
    boundaries = [
        0,
        *[int(i) + 1 for i in peaks if i >= 2 and i < len(feat) - 2],
        len(feat),
    ]
    # Keep the analysis useful over long stable arrangements.
    max_blocks = max(2, int(24 / (2 * bar)))
    boundaries = sorted(
        {
            index
            for a, b in zip(boundaries[:-1], boundaries[1:], strict=True)
            for index in range(a, b, max_blocks)
        }
        | {len(feat)}
    )
    sections, signatures = [], []
    rests = []
    quiet = ndimage.uniform_filter1d(energy, size=max(1, int(0.8 / dt))) < 0.022
    for group in np.split(
        np.flatnonzero(quiet), np.where(np.diff(np.flatnonzero(quiet)) > 1)[0] + 1
    ):
        if len(group) * dt > 0.65:
            rests.append([float(times[group[0]]), float(times[group[-1]])])
    for a, b in zip(boundaries[:-1], boundaries[1:], strict=True):
        start, end = float(edges[a]), float(edges[b])
        mask = (times >= start) & (times < end)
        # Relative chroma contours across the phrase measure sequence similarity,
        # with spectral averages contributing a smaller timbre term.
        chroma_sequence = []
        for left, right in zip(
            np.linspace(start, end, 9)[:-1], np.linspace(start, end, 9)[1:], strict=True
        ):
            slice_mask = (times >= left) & (times < right)
            chroma_sequence.append(chroma[:, slice_mask].mean(axis=1))
        sequence = np.array(chroma_sequence)
        sequence /= np.maximum(np.linalg.norm(sequence, axis=1, keepdims=True), 1e-8)
        timbre = np.mean(feat[a:b], axis=0)
        signature = (sequence, timbre)
        similarities = [
            float(np.mean(np.sum(sequence * s[0], axis=1)))
            - 0.12 * np.linalg.norm(timbre - s[1])
            for s in signatures
        ]
        family = (
            int(np.argmax(similarities))
            if similarities and max(similarities) > 0.82
            else len(signatures)
        )
        if family == len(signatures):
            signatures.append(signature)
        sections.append(
            dict(
                start=start,
                end=end,
                group=chr(65 + family),
                energy=float(np.clip(np.mean(energy[mask]), 0, 1)),
                lead=float(np.clip(np.mean(lead[mask]) * 2, 0, 1)),
                chords_per_bar=float(
                    np.sum((changes >= start) & (changes < end)) * bar / (end - start)
                ),
            )
        )
    repeats = {
        g: [s["start"] for s in sections if s["group"] == g]
        for g in {s["group"] for s in sections}
    }
    result = dict(
        bpm=60 / (2 * eighth),
        grouping=grouping,
        beats=beats,
        bars=bars,
        sections=sections,
        rests=rests,
        key=key,
        repeats=repeats,
        meter_confidence=score,
        analysis="acoustic periodicity and automatic chart boundary fit; spectral-energy and recurrence section estimates; lead is midrange prominence proxy",
    )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{slug}.json").write_text(json.dumps(result, indent=2))
    print(
        slug,
        round(result["bpm"], 2),
        grouping,
        round(first, 2),
        len(sections),
        key,
        flush=True,
    )


if __name__ == "__main__":
    import sys

    for slug in sys.argv[1:] or ["sakhi", "kizhakku", "pavazha", "radhimaa", "flower"]:
        analyze(slug)
