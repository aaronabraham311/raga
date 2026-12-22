import json
from pathlib import Path

import numpy as np
from examples.picked_guitar import OPEN, RATE, Guitar
from scipy import ndimage, signal
from scipy.io import wavfile

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "experiments/audio-guitar/artifacts/audio"
OUT = ROOT / "runs/arrange/melody"
SONGS = ("sakhi", "kizhakku", "pavazha", "radhimaa", "flower")
HOP = 220
SR = 11025
FFT = 2048
MIDI = np.arange(52, 85)


def spectrum(audio, rate):
    wave = signal.resample_poly(audio, SR, rate)
    return np.abs(signal.stft(wave, SR, nperseg=FFT, noverlap=FFT - HOP)[2])


def extract(source):
    rate, wave = wavfile.read(source)
    duration = len(wave) / rate
    audio = wave.astype(np.float32)
    mid = audio.mean(axis=1) if audio.ndim == 2 else audio
    amp = spectrum(mid, rate)
    if audio.ndim == 2 and audio.shape[1] == 2:
        side = spectrum((audio[:, 0] - audio[:, 1]) * 0.5, rate)
        amp *= 0.45 + 0.55 * amp / np.maximum(amp + side, 1e-10)
    energy = np.sqrt((amp**2).mean(axis=0))
    # Compare harmonic peaks to their immediate spectral neighborhood.
    floor = ndimage.uniform_filter1d(amp, 21, axis=0)
    contrast = (
        np.maximum(amp - 0.85 * floor, 0)
        / np.maximum(floor, np.percentile(floor, 80) * 0.2 + 1e-10) ** 0.65
    )
    hz = 440 * 2 ** ((MIDI - 69) / 12)
    evidence = np.zeros((len(MIDI), amp.shape[1]))
    for harmonic, weight in enumerate([1, 0.85, 0.7, 0.55, 0.4, 0.3], 1):
        index = (hz * harmonic * FFT / SR).round().astype(int)
        evidence += weight * np.maximum.reduce(
            [contrast[np.clip(index + offset, 0, FFT // 2)] for offset in (-1, 0, 1)]
        )
    median = np.median(evidence, axis=0)
    scores = np.log((evidence + 1e-7) / (median + 1e-7))
    scores -= 0.12 * ((MIDI[:, None] - 68) / 12) ** 2
    quiet = energy < max(np.percentile(energy, 85) * 0.045, 1e-8)
    emissions = np.vstack((scores, np.full(len(energy), 0.83) + quiet * 10))
    jump = np.abs(MIDI[:, None] - MIDI)
    cost = np.full((len(MIDI) + 1, len(MIDI) + 1), 1.2)
    cost[:-1, :-1] = (jump > 0) * 1.7 + np.minimum(jump, 14) * 0.17
    cost[-1, -1] = 0
    trace = np.zeros(emissions.shape, dtype=np.int16)
    best = emissions[:, 0]
    for frame in range(1, len(energy)):
        candidates = best[:, None] - cost
        trace[:, frame] = candidates.argmax(axis=0)
        best = candidates.max(axis=0) + emissions[:, frame]
    path = np.zeros(len(energy), dtype=int)
    path[-1] = best.argmax()
    for i in range(len(path) - 1, 0, -1):
        path[i - 1] = trace[path[i], i]
    edges = np.r_[0, np.flatnonzero(np.diff(path)) + 1, len(path)]
    notes = []
    last_string, last_fret = 2, 4
    for a, b in zip(edges, edges[1:], strict=False):
        if b - a < 5 or path[a] == len(MIDI):
            continue
        midi = int(MIDI[path[a]])
        placements = [
            (6 - i, midi - op) for i, op in enumerate(OPEN) if 0 <= midi - op <= 20
        ]
        string, fret = min(
            placements,
            key=lambda p: (
                abs(p[1] - last_fret) * 0.65
                + abs(p[0] - last_string) * 0.8
                + 0.35 * abs(p[1] - 4)
            ),
        )
        last_string, last_fret = string, fret
        confidence = 1 - np.exp(-max(0, scores[path[a], a:b].mean()))
        notes.append(
            dict(
                start=max(0, (a - 0.5) * HOP / SR),
                end=min(duration, (b - 0.5) * HOP / SR),
                midi=midi,
                string=string,
                fret=fret,
                confidence=round(float(confidence), 3),
            )
        )
    return duration, notes


def generate(slug):
    source = SOURCE / f"{slug}.wav"
    dst = OUT / f"{slug}.wav"
    meta = dst.with_suffix(".json")
    if all(
        p.exists()
        and p.stat().st_mtime
        >= max(source.stat().st_mtime, Path(__file__).stat().st_mtime)
        for p in (dst, meta)
    ):
        return
    duration, notes = extract(source)
    synth = Guitar(duration)
    for n in notes:
        synth.events.append((n["start"], 6 - n["string"], n["midi"], 0.9, n["end"]))
    OUT.mkdir(exist_ok=True, parents=True)
    wavfile.write(dst, RATE, np.rint(synth.render() * 32767).astype(np.int16))

    def bounds(key):
        return [min(n[key] for n in notes), max(n[key] for n in notes)] if notes else []

    stats = dict(
        note_count=len(notes),
        midi_range=bounds("midi"),
        fret_range=bounds("fret"),
        active_fraction=sum(n["end"] - n["start"] for n in notes) / duration,
        fret_jumps_over_five=sum(
            abs(a["fret"] - b["fret"]) > 5
            for a, b in zip(notes, notes[1:], strict=False)
        ),
    )
    meta.write_text(
        json.dumps(
            dict(
                duration=duration,
                notes=notes,
                stats=stats,
                label="Estimated single-note guitar lead • standard tuning, no capo • concert pitch for separate playback alongside backing",
                limitations="Predominant pitch in a full mix may follow accompaniment. Confidence reflects local spectral contrast, not calibrated accuracy. Sustained repeated notes and slides are simplified.",
            ),
            indent=2,
        )
    )
    print(slug, stats, flush=True)


if __name__ == "__main__":
    for song in SONGS:
        generate(song)
