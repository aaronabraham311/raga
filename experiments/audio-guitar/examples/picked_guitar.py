"""Render fingerpicked guitar guides locally. MIDI pitches include the capo."""

from functools import lru_cache

import numpy as np
from scipy import signal

RATE = 22050
OPEN = (40, 45, 50, 55, 59, 64)


def pitches(frets, capo):
    if len(frets) != 6 or any(f not in "x0123456789" for f in frets):
        raise ValueError(f"Invalid shape {frets}")
    return [
        (i, n + int(f) + capo)
        for i, (n, f) in enumerate(zip(OPEN, frets, strict=True))
        if f != "x"
    ]


@lru_cache(None)
def pluck(string, midi, variety):
    """Damped partials, a short pick transient and a resonant soundboard."""
    rng = np.random.default_rng(777 * midi + string * 5 + variety)
    t = np.arange(3 * RATE) / RATE
    hz = 440 * 2 ** ((midi - 69 + rng.uniform(-0.012, 0.012)) / 12)
    x = np.zeros_like(t)
    pick = rng.uniform(0.125, 0.206)
    for n in range(1, min(33, int(9000 / hz))):
        freq = hz * n * np.sqrt(1 + 0.00005 * (n * n - 1))
        tone = np.sin(np.pi * n * pick) * n**-1.48
        body = sum(
            g / (1 + ((freq - f) / w) ** 2)
            for f, g, w in [
                (104, 0.62, 13),
                (195, 1, 21),
                (378, 0.58, 47),
                (480, 0.38, 50),
            ]
        )
        phase = 2 * np.pi * freq * (t - 0.00026 * np.exp(-t * 25)) + rng.uniform(
            -0.12, 0.12
        )
        damp = np.exp(-t * (1.12 + 0.0012 * freq + 0.15 * n))
        x += tone * (0.65 + body) * damp * np.sin(phase)
    x *= 1 - np.exp(-t * 650)
    x += 0.024 * rng.normal(size=t.size) * np.exp(-t * 145)
    return x / np.sqrt(np.mean(x[: RATE // 4] ** 2))


class Guitar:
    def __init__(self, seconds):
        self.duration = seconds
        self.events = []
        self.strokes = []
        self.rng = np.random.default_rng(52)

    def brush(self, t, notes, gain, stop, spacing=0.012):
        self.strokes.append((t, notes))
        for i, (string, midi) in enumerate(notes):
            start = t + spacing * i + self.rng.uniform(-0.003, 0.003)
            self.events.append(
                (start, string, midi, gain * self.rng.uniform(0.92, 1.08), stop)
            )

    def render(self):
        out = np.zeros(round(self.duration * RATE))
        next_pluck = [self.duration] * 6
        for t, string, midi, gain, stop in sorted(self.events, reverse=True):
            start = round(t * RATE)
            end = round(min(stop, next_pluck[string], self.duration) * RATE)
            next_pluck[string] = t
            if not 0 <= start < end:
                continue
            note = pluck(string, midi, int(self.rng.integers(3)))
            part = note[: end - start] * gain
            release = min(round(0.045 * RATE), len(part))
            part[-release:] *= np.linspace(1, 0, release)
            out[start : start + len(part)] += part
        # Short room reflections, with the dry attack left in place.
        times = np.arange(int(0.42 * RATE)) / RATE
        impulse = self.rng.normal(size=len(times)) * np.exp(-times * 13)
        impulse[:250] = 0
        impulse *= 0.16 / np.linalg.norm(impulse)
        impulse[0] = 1
        out = signal.fftconvolve(out, impulse)[: len(out)]
        return np.tanh(0.15 * out)


def rough_pass(segments):
    """Brush the original concert-pitch predictions, with no capo."""
    guitar = Guitar(segments[-1]["end"])
    for s in segments:
        if s["chord"] == "N":
            continue
        chord = s["chord"]
        root = "C C# D D# E F F# G G# A A# B".split().index(chord.rstrip("m"))
        # A or low E string barre, whichever lands closer to the nut.
        fret, shape = min(
            ((root - 4) % 12, "133111" if chord.endswith("m") else "133211"),
            ((root - 9) % 12, "x13321" if chord.endswith("m") else "x13331"),
        )
        notes = pitches(shape, fret - 1)
        for t in np.arange(s["start"], s["end"] - 0.05, 1.5):
            guitar.brush(t, notes, 0.63, s["end"])
    return guitar.render()
