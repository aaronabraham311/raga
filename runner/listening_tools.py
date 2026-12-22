import io
import math
import wave

import numpy as np
from mir_eval import chord
from scipy.io import wavfile
from scipy.signal import find_peaks

from evals.scorers.chord_labels import prediction_label
from runner.relisten import NOTES, _peak_times, _pitch_vectors, _rank, _spectrum

TOOLS = (
    'Request a local tool with JSON {"tool":"listen","start":2.0,"end":4.5} '
    "(times in original clip seconds). Choose any passage of up to 30 s. "
    "listen returns the original passage for native-audio models or measured pitches for text-only models; "
    'optional "speed":0.5–1.0 slows playback while approximately preserving pitch. '
    "pitch reports dominant pitch classes; bass reports low-frequency notes; "
    "spectrum reports prominent frequencies and note names; beats reports attack times and possible pulse; "
    'compare checks pitch and bass support for the current chart and alternative chords, optional "chords":["C","Am"]. '
    "All measurements are approximate evidence from the original audio; evaluate alternatives and sustained notes yourself."
)
_TOOL_NAMES = {"listen", "pitch", "beats", "bass", "spectrum", "compare"}
_MAX_SECONDS = 30
_TRIADS = tuple(
    (note + suffix, i, (i, (i + third) % 12, (i + 7) % 12))
    for i, note in enumerate(NOTES)
    for suffix, third in (("", 4), ("m", 3))
)


def _number(action: dict, field: str, default: float | None = None) -> float:
    value = action.get(field, default)
    if type(value) not in (int, float):
        raise ValueError(f"{field} must be a finite number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number")
    return number


def _crop(wav: bytes, start: float, end: float) -> tuple[bytes, float, float]:
    with wave.open(io.BytesIO(wav)) as source:
        rate = source.getframerate()
        count = source.getnframes()
        duration = count / rate
        # The model sees a five-decimal clip duration, and its request is
        # ultimately aligned to the nearest sample. Accept either rounding.
        tolerance = max(0.5 / rate, 0.000005) + 1e-9
        if duration < end <= duration + tolerance:
            end = duration
        if not 0 <= start < end <= duration or end - start > _MAX_SECONDS + 1e-9:
            raise ValueError(
                "Choose a nonempty passage inside the clip, up to 30 seconds"
            )
        first, last = round(start * rate), min(count, round(end * rate))
        if last <= first:
            raise ValueError("Passage contains no audio samples")
        source.setpos(first)
        raw = source.readframes(last - first)
        params = source.getparams()
        if len(raw) != (last - first) * params.nchannels * params.sampwidth:
            raise ValueError("Incomplete PCM audio")
    output = io.BytesIO()
    with wave.open(output, "wb") as dest:
        dest.setparams(params)
        dest.writeframes(raw)
    return output.getvalue(), first / rate, last / rate


def _samples(wav: bytes) -> tuple[int, np.ndarray]:
    rate, raw = wavfile.read(io.BytesIO(wav))
    # Scipy left-justifies 24-bit PCM in int32. Normalize each PCM format by
    # its storage width, preserving channels so opposite phases do not cancel.
    if np.issubdtype(raw.dtype, np.unsignedinteger):
        scale = (np.iinfo(raw.dtype).max + 1) / 2
        samples = raw.astype(float) / scale - 1
    elif np.issubdtype(raw.dtype, np.signedinteger):
        scale = float(-int(np.iinfo(raw.dtype).min))
        samples = raw.astype(float) / scale
    else:
        raise ValueError("Expected integer PCM WAV")
    if samples.ndim == 1:
        samples = samples[:, None]
    return rate, samples


def _slow(wav: bytes, speed: float) -> bytes:
    rate, samples = _samples(wav)
    fft_size = max(32, 2 ** round(math.log2(rate * 0.046)))
    hop = fft_size // 4
    window = np.hanning(fft_size)[:, None]
    padded = np.pad(samples, ((fft_size // 2, 2 * fft_size), (0, 0)))
    spectra = np.array(
        [
            np.fft.rfft(padded[start : start + fft_size] * window, axis=0)
            for start in range(0, len(padded) - fft_size + 1, hop)
        ]
    )
    length = round(len(samples) / speed)
    frame_count = math.ceil((length + fft_size // 2) / hop) + 1
    out = np.zeros((frame_count * hop + fft_size, samples.shape[1]))
    normalization = np.zeros((len(out), 1))
    phase = np.angle(spectra[0])
    phase_step = (2 * np.pi * hop * np.arange(fft_size // 2 + 1) / fft_size)[:, None]
    for index in range(frame_count):
        time = index * speed
        base = int(time)
        fraction = time - base
        first, second = spectra[base : base + 2]
        magnitude = (1 - fraction) * np.abs(first) + fraction * np.abs(second)
        frame = np.fft.irfft(magnitude * np.exp(1j * phase), n=fft_size, axis=0)
        start = index * hop
        out[start : start + fft_size] += frame * window
        normalization[start : start + fft_size] += window**2
        deviation = np.angle(second) - np.angle(first) - phase_step
        phase += phase_step + (deviation + np.pi) % (2 * np.pi) - np.pi
    out = out[fft_size // 2 : fft_size // 2 + length] / np.maximum(
        normalization[fft_size // 2 : fft_size // 2 + length], 1e-10
    )
    buffer = io.BytesIO()
    wavfile.write(
        buffer, rate, np.rint(np.clip(out, -1, 32767 / 32768) * 32768).astype(np.int16)
    )
    return buffer.getvalue()


def _notes(spectrum: np.ndarray, bin_hz: float, low: float, high: float) -> str:
    peaks, _ = find_peaks(spectrum)
    peaks = peaks[(peaks * bin_hz >= low) & (peaks * bin_hz <= high)]
    if not len(peaks) or spectrum.max() == 0:
        return "-"
    ranked = sorted(peaks, key=lambda i: spectrum[i], reverse=True)[
        : 4 if high > 250 else 2
    ]
    result = []
    for index in ranked:
        if spectrum[index] < spectrum.max() * 0.03:
            continue
        a, b, c = np.log(np.maximum(spectrum[index - 1 : index + 2], 1e-20))
        denominator = a - 2 * b + c
        shift = 0.5 * (a - c) / denominator if denominator else 0
        frequency = (index + shift) * bin_hz
        midi = round(69 + 12 * math.log2(frequency / 440))
        result.append(f"{NOTES[midi % 12]}{midi // 12 - 1}:{frequency:.0f}Hz")
    return ",".join(result) or "-"


def _pulse(samples: np.ndarray, rate: int, origin: float) -> str:
    times, spectra, _ = _spectrum(samples, rate, 0.03, 0.015)
    flux = np.zeros(len(times))
    flux[1:] = np.maximum(np.diff(spectra, axis=0), 0).sum(axis=1)
    attacks = _peak_times(times + origin, flux, float(flux.max()) * 0.12)
    if len(times) < 80 or not np.any(flux):
        return f"Attack candidates (original s): {attacks}; pulse uncertain."
    hop = times[1] - times[0]
    centered = flux - flux.mean()
    autocorrelation = np.correlate(centered, centered, mode="full")[len(flux) - 1 :]
    low, high = round(0.3 / hop), min(len(flux) - 1, round(1.0 / hop))
    peaks, _ = find_peaks(autocorrelation)
    peaks = peaks[(peaks >= low) & (peaks <= high)]
    strength = autocorrelation[0]
    periodic = [
        i
        for i in sorted(peaks, key=lambda i: autocorrelation[i], reverse=True)
        if autocorrelation[i] > 0.1 * strength
    ][:3]
    bpms = ", ".join(str(round(60 / (i * hop))) for i in periodic) or "uncertain"
    return f"Attack candidates (original s): {attacks}; plausible periodicities (BPM, may be subdivisions): {bpms}."


def _candidate(symbol: str):
    normalized = prediction_label(symbol)
    if normalized == "X":
        return None
    if normalized == "N":
        return symbol, -1, ()
    root, bitmap, _ = chord.encode(normalized, reduce_extended_chords=True)
    return (
        symbol,
        root,
        tuple((root + i) % 12 for i, enabled in enumerate(bitmap) if enabled == 1),
    )


def _compare(
    vector: np.ndarray, bass: np.ndarray, candidates: list, current: str | None
) -> str:
    if not np.any(vector):
        return "no measurable pitched energy"

    def rank(candidate):
        _, root, pitches = candidate
        if root < 0:
            return 0.0, 0.0
        coverage = vector[list(pitches)].sum() / vector.sum()
        low_support = bass[root] / bass.sum() if np.any(bass) else 0.0
        return float(coverage), float(low_support)

    ranked = sorted(_TRIADS, key=lambda c: sum(rank(c)), reverse=True)
    selected = list(candidates)
    if current and (item := _candidate(current)) is not None:
        selected.insert(0, item)
    selected.extend(ranked[:2])
    unique = {item[0]: item for item in selected}
    return " ".join(
        f"{name}:{coverage:.0%}/{support:.0%}"
        for name, item in unique.items()
        for coverage, support in (rank(item),)
    )


def inspect_clip(
    wav: bytes, events: list[dict], action: dict, *, audio: bool
) -> tuple[str, bytes | None]:
    """Perform a bounded acoustic query on original clip bytes."""
    if not isinstance(action, dict):
        raise ValueError("Listening action must be a JSON object")
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in _TOOL_NAMES:
        raise ValueError("Unknown listening tool")
    start, end = _number(action, "start"), _number(action, "end")
    speed = _number(action, "speed", 1)
    if not 0.5 <= speed <= 1 or (tool != "listen" and speed != 1):
        raise ValueError("listen speed must be between 0.5 and 1")
    requested = action.get("chords", action.get("candidates", []))
    if (
        not isinstance(requested, list)
        or len(requested) > 6
        or any(not isinstance(c, str) or len(c) > 24 for c in requested)
    ):
        raise ValueError("chords must be an array of up to six chord symbols")
    candidates = []
    for symbol in requested:
        item = _candidate(symbol)
        if item is None:
            raise ValueError(f"Unsupported candidate chord: {symbol!r}")
        candidates.append(item)
    excerpt, origin, limit = _crop(wav, start, end)
    header = f"Original passage {origin:.3f}–{limit:.3f}s."
    if tool == "listen" and audio:
        playback = excerpt if speed == 1 else _slow(excerpt, speed)
        return (
            f"{header} Playback speed {speed:g}x; all chart times remain on the original clip clock.",
            playback,
        )

    rate, samples = _samples(excerpt)
    samples -= samples.mean(axis=0)
    if not np.any(samples):
        return f"{header} No measurable signal.", None
    if tool == "beats":
        return f"{header} {_pulse(samples, rate, origin)}", None

    times, spectra, bin_hz = _spectrum(samples, rate, 0.4, 0.1)
    chroma, bass = _pitch_vectors(spectra, bin_hz)
    max_rows = 20 if tool == "compare" else 40
    step = max(0.25, math.ceil((limit - origin) / (max_rows * 0.25)) * 0.25)
    rows = []
    for offset in np.arange(0, limit - origin, step):
        selected = (times >= offset) & (times < offset + step)
        if not np.any(selected):
            continue
        time = origin + offset
        vector, low = chroma[selected].sum(axis=0), bass[selected].sum(axis=0)
        spectrum = spectra[selected].mean(axis=0)
        if tool == "spectrum":
            values = _notes(spectrum, bin_hz, 40, 2000)
        elif tool == "bass":
            values = _notes(spectrum, bin_hz, 40, 250)
        elif tool == "compare":
            midpoint = (time + min(time + step, limit)) / 2
            current = next(
                (e["chord"] for e in events if e["start"] <= midpoint < e["end"]),
                None,
            )
            values = f"PC {_rank(vector, 4)}; bass {_rank(low, 2)}; " + _compare(
                vector, low, candidates, current
            )
        else:
            values = f"{_rank(vector, 4)}/{_rank(low, 2)}"
        rows.append(f"{time:.2f} {values}")
    meaning = {
        "spectrum": "Spectral peaks (notes/Hz, may be overtones)",
        "bass": "Low-band peaks (40–250 Hz; may include overtones)",
        "compare": "Pitch coverage/bass root-energy shares for chord candidates (heuristic, not probabilities)",
    }.get(
        tool,
        "Strongest measured pitch classes/low-band pitch classes (may be overtones)",
    )
    report = (
        f"{header} Each {step:g}s bin starts at the stated original time. {meaning}.\n"
        + " | ".join(rows)
    )
    if tool in ("listen", "pitch"):
        change = np.zeros(len(times))
        if len(times) >= 3:
            norms = np.linalg.norm(chroma, axis=1, keepdims=True)
            normalized = chroma / np.maximum(norms, 1e-20)
            change[1:-1] = 1 - np.sum(normalized[:-2] * normalized[2:], axis=1)
            quiet = (norms[:-2, 0] == 0) & (norms[2:, 0] == 0)
            change[1:-1][quiet] = 0
        changes = _peak_times(times + origin, change, 0.24)
        report += f"\nHarmonic change candidates (original s): {changes}. " + _pulse(
            samples, rate, origin
        )
    return report, None
