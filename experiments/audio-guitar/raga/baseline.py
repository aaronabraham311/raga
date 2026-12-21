import argparse
import cmath
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from array import array
from pathlib import Path

NOTES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
SAMPLE_RATE = 11025
FRAME = 4096
HOP = 2048
BLOCK_SECONDS = 0.5
VERSION = "fft-triad-v0"


def frame_parameters(rate):
    # Preserve approximately 372 ms analysis windows across input rates.
    size = 2 ** round(math.log2(FRAME * rate / SAMPLE_RATE))
    return max(256, size), max(128, size // 2)


def fft(values):
    """Iterative radix-2 FFT with no third-party runtime dependency."""
    n = len(values)
    out = [complex(v) for v in values]
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            out[i], out[j] = out[j], out[i]
    size = 2
    while size <= n:
        step = cmath.exp(-2j * math.pi / size)
        for start in range(0, n, size):
            weight = 1 + 0j
            for k in range(start, start + size // 2):
                even, odd = out[k], weight * out[k + size // 2]
                out[k], out[k + size // 2] = even + odd, even - odd
                weight *= step
        size *= 2
    return out


def load_wav(path, start, duration):
    with wave.open(str(path), "rb") as audio:
        sample_width = audio.getsampwidth()
        if sample_width not in (2, 3) or audio.getcomptype() != "NONE":
            raise ValueError("Expected uncompressed 16-bit or 24-bit PCM WAV.")
        rate, channels = audio.getframerate(), audio.getnchannels()
        first = round(start * rate)
        if first >= audio.getnframes():
            raise ValueError("Start time is beyond the end of the audio.")
        audio.setpos(first)
        raw = audio.readframes(round(duration * rate))
        if len(raw) % (sample_width * channels):
            raise ValueError("Audio excerpt contains a truncated PCM frame.")
        if sample_width == 2:
            samples = array("h", raw)
            if sys.byteorder != "little":
                samples.byteswap()
        else:
            samples = [
                int.from_bytes(raw[i : i + 3], "little", signed=True)
                for i in range(0, len(raw), 3)
            ]
        scale = 2 ** (8 * sample_width - 1)
        mono = [
            sum(samples[i : i + channels]) / (scale * channels)
            for i in range(0, len(samples), channels)
        ]
        if not mono:
            raise ValueError("Audio excerpt is empty.")
        return mono, rate


def load_audio(path, start, duration):
    if path.suffix.lower() == ".wav":
        return load_wav(path, start, duration)
    converter = shutil.which("afconvert")
    if converter:
        with tempfile.TemporaryDirectory(prefix="raga-") as scratch:
            converted = Path(scratch) / "audio.wav"
            conversion = subprocess.run(
                [
                    converter,
                    str(path),
                    str(converted),
                    "-f",
                    "WAVE",
                    "-d",
                    f"LEI16@{SAMPLE_RATE}",
                    "-c",
                    "1",
                ],
                capture_output=True,
                text=True,
            )
            if conversion.returncode:
                raise ValueError(
                    "afconvert failed: "
                    + conversion.stderr.strip()
                    + " Supply a decoded 16-bit PCM WAV instead."
                )
            return load_wav(converted, start, duration)
    if path.suffix.lower() != ".wav":
        raise ValueError(
            "MP3 requires macOS afconvert. Supply a 16-bit PCM WAV on other systems."
        )
    return load_wav(path, start, duration)


def estimate(samples, rate, offset=0.0, diagnostics=None, bass_diagnostics=None):
    frame_size, hop = frame_parameters(rate)
    duration = len(samples) / rate
    count = math.ceil(duration / BLOCK_SECONDS)
    chroma = [[0.0] * 12 for _ in range(count)]
    bass = [[0.0] * 12 for _ in range(count)] if bass_diagnostics is not None else None
    energies = [0.0] * count
    window = [
        0.5 - 0.5 * math.cos(2 * math.pi * i / (frame_size - 1))
        for i in range(frame_size)
    ]
    # Center frames on hop times, with zero padding at the excerpt edges.
    for center in range(0, len(samples), hop):
        frame = [
            samples[i] if 0 <= i < len(samples) else 0.0
            for i in range(center - frame_size // 2, center + frame_size // 2)
        ]
        block = min(int(center / rate / BLOCK_SECONDS), count - 1)
        energies[block] = max(
            energies[block], math.sqrt(sum(x * x for x in frame) / frame_size)
        )
        spectrum = [
            abs(x)
            for x in fft([x * w for x, w in zip(frame, window, strict=True)])[
                : frame_size // 2 + 1
            ]
        ]
        # Local peaks reduce the influence of spectral leakage. Parabolic
        # interpolation refines their frequencies before octave folding.
        for k in range(2, len(spectrum) - 1):
            a, b, c = spectrum[k - 1 : k + 2]
            if b <= a or b < c or b < 1e-8:
                continue
            denominator = a - 2 * b + c
            shift = 0.5 * (a - c) / denominator if denominator else 0.0
            frequency = (k + shift) * rate / frame_size
            if bass is not None and 40 <= frequency <= 250:
                midi = 69 + 12 * math.log2(frequency / 440)
                bass[block][round(midi) % 12] += b
            if 65 <= frequency <= 2000:
                midi = 69 + 12 * math.log2(frequency / 440)
                chroma[block][round(midi) % 12] += b
    templates = [
        (NOTES[root] + suffix, {(root + interval) % 12 for interval in intervals})
        for root in range(12)
        for suffix, intervals in [("", (0, 4, 7)), ("m", (0, 3, 7))]
    ]
    segments = []
    for block, vector in enumerate(chroma):
        norm = math.sqrt(sum(x * x for x in vector))
        if bass_diagnostics is not None:
            bass_norm = math.sqrt(sum(x * x for x in bass[block]))
            bass_diagnostics.append(
                {
                    "start": offset + block * BLOCK_SECONDS,
                    "bass_chroma_l2": dict(
                        zip(
                            NOTES,
                            [v / bass_norm if bass_norm else 0.0 for v in bass[block]],
                            strict=True,
                        )
                    ),
                    "low_energy": energies[block] < 0.003 or norm == 0,
                }
            )
        if energies[block] < 0.003 or norm == 0:
            label, score, margin = "N", 0.0, 0.0
        else:
            ranked = sorted(
                (
                    (sum(vector[i] for i in notes) / (math.sqrt(3) * norm), name)
                    for name, notes in templates
                ),
                reverse=True,
            )
            score, label = ranked[0]
            margin = score - ranked[1][0]
            if diagnostics is not None:
                diagnostics.append(
                    {
                        "start": offset + block * BLOCK_SECONDS,
                        "chroma_l2": dict(
                            zip(NOTES, [value / norm for value in vector], strict=True)
                        ),
                        "template_scores": {name: value for value, name in ranked},
                    }
                )
        start = offset + block * BLOCK_SECONDS
        end = offset + min((block + 1) * BLOCK_SECONDS, duration)
        item = {
            "start": round(start, 4),
            "end": round(end, 4),
            "chord": label,
            "similarity": round(score, 4),
            "margin": round(margin, 4),
        }
        if segments and segments[-1]["chord"] == label:
            # Keep the weakest block's scores visible when merging labels.
            segments[-1]["end"] = item["end"]
            for key in ("similarity", "margin"):
                segments[-1][key] = min(segments[-1][key], item[key])
        else:
            segments.append(item)
    return segments


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("Must be finite and greater than zero.")
    return number


def nonnegative(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("Must be finite and nonnegative.")
    return number


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Dependency-free diagnostic baseline, not a trained chord recognizer.\n"
            "\n"
            "PCM WAV -> FFT peak chroma -> cosine similarity to 24 triads.\n"
            "MP3 conversion is available through macOS afconvert; audio stays local.\n"
        )
    )
    parser.add_argument("audio", type=Path)
    parser.add_argument("--start", type=nonnegative, default=0.0)
    parser.add_argument("--duration", type=positive, default=30.0)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.audio.is_file():
        parser.error(f"Audio file does not exist: {args.audio}")
    if args.audio.resolve() == args.output.resolve():
        parser.error("Output must differ from the source audio.")
    began = time.perf_counter()
    try:
        samples, rate = load_audio(args.audio, args.start, args.duration)
        segments = estimate(samples, rate, args.start)
    except (ValueError, wave.Error, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Could not analyze audio: {error}\n")
    result = {
        "baseline": VERSION,
        "source": {
            "filename": args.audio.name,
            "sha256": hashlib.sha256(args.audio.read_bytes()).hexdigest(),
        },
        "excerpt": {
            "start": args.start,
            "end": round(args.start + len(samples) / rate, 4),
        },
        "config": {
            "sample_rate": rate,
            "frame_samples": frame_parameters(rate)[0],
            "hop_samples": frame_parameters(rate)[1],
            "block_seconds": BLOCK_SECONDS,
            "silence_rms_threshold": 0.003,
            "vocabulary": "12 major + 12 minor triads; N = low energy",
            "tuning": "A4=440 Hz; no tuning estimation",
        },
        "runtime_seconds": round(time.perf_counter() - began, 3),
        "python": sys.version.split()[0],
        "score_note": "Cosine similarities and margins are not calibrated probabilities. Merged segments report their weakest block scores.",
        "timestamp_note": "Absolute source seconds; 0.5-second blocks, not precise chord onsets.",
        "segments": segments,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    for item in segments:
        print(
            f"{item['start']:7.2f}–{item['end']:7.2f}  {item['chord']:3}  similarity={item['similarity']:.3f} margin={item['margin']:.3f}"
        )
    print(f"Saved {args.output} ({result['runtime_seconds']:.2f}s)")
