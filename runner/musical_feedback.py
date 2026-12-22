from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from mir_eval import chord
from scipy.signal import find_peaks

from evals.scorers.chord_labels import prediction_label
from runner.listening_tools import _samples
from runner.relisten import NOTES, _pitch_vectors, _rank, _spectrum

_HOP = 0.1
_TRIADS = tuple(note + suffix for note in NOTES for suffix in ("", "m"))


@dataclass(frozen=True)
class Features:
    duration: float
    times: np.ndarray
    chroma: np.ndarray
    bass: np.ndarray
    active: np.ndarray
    reliability: np.ndarray
    changes: np.ndarray
    alternatives: np.ndarray


@dataclass(frozen=True)
class Shape:
    pitches: tuple[int, ...]
    root: int
    third: int | None


@lru_cache(maxsize=256)
def _shape(symbol: str) -> Shape | None:
    normalized = prediction_label(symbol)
    if normalized in ("N", "X"):
        return None
    root, bitmap, _ = chord.encode(
        normalized.split("/")[0], reduce_extended_chords=True
    )
    pitches = tuple((root + i) % 12 for i, enabled in enumerate(bitmap) if enabled == 1)
    third = (
        3 if bitmap[3] and not bitmap[4] else 4 if bitmap[4] and not bitmap[3] else None
    )
    return Shape(pitches, root, third)


def _normalized(values: np.ndarray) -> np.ndarray:
    return values / np.maximum(values.sum(axis=1, keepdims=True), 1e-20)


def _fit(
    shape: Shape | None,
    chroma: np.ndarray,
    bass: np.ndarray,
    active: np.ndarray,
    reliability: np.ndarray,
    *,
    silence: bool = False,
) -> np.ndarray:
    if shape is None:
        if silence:
            return np.where(active, 0.5 * (1 - reliability), 1.0)
        return np.zeros(len(chroma))
    coverage = chroma[:, list(shape.pitches)].sum(axis=1)
    third_support = np.full(len(chroma), 0.5)
    if shape.third is not None:
        expected = chroma[:, (shape.root + shape.third) % 12]
        competing = chroma[:, (shape.root + 7 - shape.third) % 12]
        audible = expected + competing >= 0.12
        third_support[audible] = expected[audible] / (
            expected[audible] + competing[audible]
        )
    # The bass contributes little: inversions and pedals are common, and a
    # strong low peak alone cannot make a poorly supported chord a good fit.
    low_support = np.where(bass.sum(axis=1) > 0, bass[:, shape.root], 0.5)
    fit = 0.80 * coverage + 0.15 * third_support + 0.05 * low_support
    return np.where(active, reliability * fit + (1 - reliability) * 0.5, 0.0)


def _harmonic_changes(chroma: np.ndarray, active: np.ndarray) -> np.ndarray:
    changes = np.zeros(len(chroma))
    for index in range(2, len(chroma) - 2):
        left = chroma[index - 2 : index].mean(axis=0)
        right = chroma[index + 1 : index + 3].mean(axis=0)
        left_active = active[index - 2 : index].all()
        right_active = active[index + 1 : index + 3].all()
        left_quiet = not active[index - 2 : index].any()
        right_quiet = not active[index + 1 : index + 3].any()
        if (left_active and right_quiet) or (left_quiet and right_active):
            changes[index] = 0.8
        elif left_active and right_active:
            norms = np.linalg.norm(left) * np.linalg.norm(right)
            if norms:
                changes[index] = 1 - np.dot(left, right) / norms
    peaks, _ = find_peaks(changes, height=0.22, distance=3)
    return peaks


@lru_cache(maxsize=16)
def _features(wav: bytes) -> Features:
    rate, samples = _samples(wav)
    if not len(samples):
        raise ValueError("Audio is empty")
    samples -= samples.mean(axis=0)
    duration = len(samples) / rate
    times, spectra, bin_hz = _spectrum(samples, rate, 0.32, _HOP)
    chroma, bass = _pitch_vectors(spectra, bin_hz)
    chroma, bass = _normalized(chroma), _normalized(bass)
    half = max(1, round(rate * _HOP / 2))
    rms = np.array(
        [
            np.sqrt(
                np.mean(
                    samples[max(0, pos - half) : min(len(samples), pos + half)] ** 2
                )
            )
            for pos in np.rint(times * rate).astype(int)
        ]
    )
    active = rms >= max(0.002, float(rms.max()) * 0.03)
    # Diffuse/noisy pitch-class energy supplies limited evidence about any chord.
    concentration = np.sort(chroma, axis=1)[:, -3:].sum(axis=1)
    reliability = np.clip((concentration - 0.40) / 0.35, 0, 1)
    candidates = np.stack(
        [_fit(_shape(symbol), chroma, bass, active, reliability) for symbol in _TRIADS],
        axis=1,
    )
    return Features(
        duration,
        times,
        chroma,
        bass,
        active,
        reliability,
        _harmonic_changes(chroma, active),
        candidates,
    )


def _timeline(events: list[dict], duration: float) -> tuple[list[str], list[float]]:
    labels, starts = [], []
    previous_end = 0.0
    for event in events:
        start, end = float(event["start"]), float(event["end"])
        if (
            not np.isfinite((start, end)).all()
            or abs(start - previous_end) > 1e-7
            or start >= end
            or end > duration + 1e-7
        ):
            raise ValueError("Expected contiguous chord spans over the source clip")
        labels.append(event["chord"])
        starts.append(start)
        previous_end = end
    if not labels or abs(previous_end - duration) > 1e-7:
        raise ValueError("Expected chord spans covering the entire source clip")
    return labels, starts


def _groups(suspect: np.ndarray, proposed: np.ndarray, alternatives: np.ndarray):
    """Group adjacent suspect frames with the same draft and alternative."""
    indices = np.flatnonzero(suspect)
    if not len(indices):
        return []
    breaks = (
        np.flatnonzero(
            (np.diff(indices) != 1)
            | (proposed[indices[1:]] != proposed[indices[:-1]])
            | (alternatives[indices[1:]] != alternatives[indices[:-1]])
        )
        + 1
    )
    return np.split(indices, breaks)


def assess(wav: bytes, events: list[dict]) -> dict:
    """Estimate acoustic fit of a chord timeline; the score is not accuracy.

    Results use original audio only. Harmonic peaks may include overtones and
    melody; timing cues may include passing notes, attacks, and changes in mix.
    Treat each issue as a candidate to inspect by ear, not a required edit.
    """
    features = _features(wav)
    duration, times, chroma, bass, active, reliability = (
        features.duration,
        features.times,
        features.chroma,
        features.bass,
        features.active,
        features.reliability,
    )
    labels, starts = _timeline(events, duration)
    index = np.searchsorted(starts, times, side="right") - 1
    proposed = np.array(labels)[index]
    fits = np.zeros(len(times))
    for label in set(labels):
        use = proposed == label
        fits[use] = _fit(
            _shape(label),
            chroma[use],
            bass[use],
            active[use],
            reliability[use],
            silence=label == "N",
        )
    # Give each center's Voronoi interval its actual duration, including clip edges.
    edges = np.concatenate(([0.0], (times[1:] + times[:-1]) / 2, [duration]))
    weights = np.diff(edges)
    harmony = float(np.dot(fits, weights) / duration)

    best_index = np.argmax(features.alternatives, axis=1)
    alternatives = np.array(_TRIADS)[best_index]
    best_fit = features.alternatives[np.arange(len(times)), best_index]
    alternatives = np.where(active, alternatives, "N")
    best_fit = np.where(active, best_fit, 1.0)
    gain = best_fit - fits
    suspect = (gain >= 0.14) & ((~active) | ((reliability >= 0.5) & (best_fit >= 0.62)))
    issues = []
    for group in _groups(suspect, proposed, alternatives):
        start, end = edges[group[0]], edges[group[-1] + 1]
        if end - start < min(0.25, duration):
            continue
        old, new = proposed[group[0]], alternatives[group[0]]
        if new == "N":
            message = f"{start:.2f}–{end:.2f}s {old}: sustained low signal; check whether N is warranted."
        else:
            pitches = _rank(chroma[group].sum(axis=0), 3)
            low = _rank(bass[group].sum(axis=0), 1)
            message = f"{start:.2f}–{end:.2f}s {old}: sustained pitch classes {pitches} (low {low}); check {new}."
        priority = float(np.dot(gain[group], weights[group]))
        issues.append((priority, message))

    boundaries = np.array(
        [
            starts[i]
            for i in range(1, len(labels))
            if _shape(labels[i - 1]) != _shape(labels[i])
            or labels[i - 1] == "N"
            or labels[i] == "N"
        ]
    )
    timing_fits = []
    for change in features.changes:
        time = times[change]
        nearest = (
            float(boundaries[np.argmin(np.abs(boundaries - time))])
            if len(boundaries)
            else None
        )
        distance = abs(nearest - time) if nearest is not None else 1.0
        timing_fits.append(max(0.0, 1 - distance / 0.5))
        if distance < 0.23:
            continue
        left = _rank(chroma[change - 2 : change].sum(axis=0), 3)
        right = _rank(chroma[change + 1 : change + 3].sum(axis=0), 3)
        if nearest is not None and distance < 0.8:
            suggestion = f"check moving the {nearest:.2f}s boundary toward {time:.2f}s."
        else:
            suggestion = f"check for a change near {time:.2f}s."
        issues.append(
            (
                0.22 + min(distance, 0.8) * 0.2,
                f"{time:.2f}s acoustic shift ({left} to {right}); {suggestion}",
            )
        )
    score = (
        0.85 * harmony + 0.15 * float(np.mean(timing_fits)) if timing_fits else harmony
    )
    ranked = sorted(issues, key=lambda issue: issue[0], reverse=True)
    return {
        "score": round(float(np.clip(score, 0, 1)), 4),
        "issues": [text for _, text in ranked[:4]],
    }
