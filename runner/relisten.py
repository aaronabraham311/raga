import io
import math

import numpy as np
from scipy.io import wavfile
from scipy.signal import find_peaks

NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def _spectrum(samples: np.ndarray, rate: int, window_s: float, hop_s: float):
    size = max(8, round(window_s * rate))
    hop = max(1, round(hop_s * rate))
    # Center analysis windows in clip time. Average magnitudes across channels so
    # an out-of-phase stereo recording does not cancel a real spectral peak.
    padded = np.pad(samples, ((size // 2, size // 2), (0, 0)))
    window = np.hanning(size)[:, None]
    fft_size = 2 ** math.ceil(math.log2(size))
    times = np.arange(0, len(samples), hop) / rate
    spectra = np.array(
        [
            np.abs(np.fft.rfft(padded[i : i + size] * window, fft_size, axis=0)).mean(
                axis=1
            )
            for i in range(0, len(samples), hop)
        ]
    )
    return times, spectra, rate / fft_size


def _pitch_vectors(spectra: np.ndarray, bin_hz: float):
    chroma = np.zeros((len(spectra), 12))
    bass = np.zeros_like(chroma)
    threshold = spectra.max() * 0.005
    for index, spectrum in enumerate(spectra):
        peaks, _ = find_peaks(spectrum, height=threshold)
        peaks = peaks[(peaks * bin_hz >= 35) & (peaks * bin_hz <= 2050)]
        # Interpolate spectral maxima before mapping to equal-tempered pitch
        # classes. This reduces bin quantization errors, especially in the bass.
        left, middle, right = (
            np.log(np.maximum(spectrum[peaks - 1], 1e-20)),
            np.log(np.maximum(spectrum[peaks], 1e-20)),
            np.log(np.maximum(spectrum[peaks + 1], 1e-20)),
        )
        denominator = left - 2 * middle + right
        shift = np.divide(
            0.5 * (left - right),
            denominator,
            out=np.zeros_like(denominator),
            where=denominator != 0,
        )
        frequencies = (peaks + shift) * bin_hz
        pitch_classes = np.rint(69 + 12 * np.log2(frequencies / 440)).astype(int) % 12
        for vector, minimum, maximum in ((chroma, 55, 2000), (bass, 40, 250)):
            include = (frequencies >= minimum) & (frequencies <= maximum)
            np.add.at(vector[index], pitch_classes[include], spectrum[peaks[include]])
    return chroma, bass


def _rank(vector: np.ndarray, count: int) -> str:
    if not np.any(vector):
        return "-"
    indices = np.argsort(-vector, kind="stable")[:count]
    return ",".join(NOTES[i] for i in indices if vector[i] >= 0.2 * vector.max())


def _peak_times(times: np.ndarray, strengths: np.ndarray, minimum: float) -> str:
    if len(times) < 3 or strengths.max() < minimum:
        return "-"
    distance = max(1, round(0.15 / (times[1] - times[0])))
    peaks, _ = find_peaks(strengths, height=minimum, distance=distance)
    strongest = sorted(peaks, key=lambda i: strengths[i], reverse=True)[:12]
    return ",".join(f"{times[i]:.2f}" for i in sorted(strongest)) or "-"


def evidence(wav: bytes, events: list[dict]) -> str:
    """Summarize measured pitch classes and change cues for a draft chord timeline."""
    rate, samples = wavfile.read(io.BytesIO(wav))
    if len(samples) == 0:
        return "Audio evidence unavailable (empty WAV)."
    samples = samples.astype(float)
    if samples.ndim == 1:
        samples = samples[:, None]
    samples -= samples.mean(axis=0)
    if not np.isfinite(samples).all() or not np.any(samples):
        return "Audio evidence: no measurable signal."

    duration = len(samples) / rate
    times, spectra, bin_hz = _spectrum(samples, rate, 0.4, 0.1)
    chroma, bass = _pitch_vectors(spectra, bin_hz)
    # At most 40 rows, so the same report remains compact for longer clips.
    step = max(0.5, math.ceil(duration / 20) * 0.5)
    rows = []
    for start in np.arange(0, duration, step):
        include = (times >= start) & (times < start + step)
        rows.append(
            f"{start:.1f} {_rank(chroma[include].sum(axis=0), 3)}/"
            f"{_rank(bass[include].sum(axis=0), 1)}"
        )

    # Difference between neighboring normalized spectra for harmonic motion.
    change = np.zeros(len(times))
    if len(times) >= 3:
        norms = np.linalg.norm(chroma, axis=1, keepdims=True)
        normalized = chroma / np.maximum(norms, 1e-20)
        change[1:-1] = 1 - np.sum(normalized[:-2] * normalized[2:], axis=1)
        quiet = (norms[:-2, 0] == 0) & (norms[2:, 0] == 0)
        change[1:-1][quiet] = 0
    change_times = _peak_times(times, change, 0.24)

    # Shorter spectral windows preserve timing of transient attacks.
    attack_times, attack_spectra, _ = _spectrum(samples, rate, 0.03, 0.015)
    flux = np.zeros(len(attack_times))
    flux[1:] = np.maximum(np.diff(attack_spectra, axis=0), 0).sum(axis=1)
    attacks = _peak_times(attack_times, flux, float(flux.max()) * 0.12)

    boundaries = [float(event["start"]) for event in events if event["start"] > 0]
    draft_starts = ",".join(f"{start:.2f}" for start in boundaries[:12]) or "-"
    if len(boundaries) > 12:
        draft_starts += ",..."
    return (
        f"Audio-only spectral cues (approximate, may contain overtones or noise). "
        f"Each {step:g}s bin: start, strongest pitch classes/strongest low-band "
        f"pitch class (40-250 Hz). '-' means none.\n"
        + " | ".join(rows)
        + f"\nHarmonic changes (s): {change_times}. Attacks (s): {attacks}."
        + f" Draft boundaries (s): {draft_starts}."
    )
