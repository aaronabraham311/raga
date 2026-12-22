import importlib.util
import math
import wave
from functools import lru_cache
from pathlib import Path

CORE_SECONDS = 50
CONTEXT_SECONDS = 5


@lru_cache(maxsize=1)
def offline_model():
    root = Path(__file__).resolve().parents[3]
    path = root / "runs/hill5/offline/transcribe.py"
    spec = importlib.util.spec_from_file_location("raga_sparse_offline", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load the frozen Sparse model at {path}")
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    return model


def _predict_window(model, path, start, duration):
    wav = model.crop_wav(path, start=start, duration=duration)
    return model.predict(wav, review=True)


def transcribe(path: Path) -> list[dict]:
    """Transcribe a PCM WAV in overlapping windows with continuous concert chords.

    Margins are duration-weighted when equal adjacent chords merge. They are
    relative model scores, not calibrated probabilities of correctness.
    """
    path = Path(path)
    with wave.open(str(path), "rb") as source:
        rate = source.getframerate()
        frames = source.getnframes()
        width = source.getsampwidth()
        if rate <= 0 or width not in (2, 3, 4):
            raise ValueError("Expected a signed PCM16, PCM24 or PCM32 WAV")
        if frames < 4 * rate:
            raise ValueError("The recording must be at least four seconds long")
    model = offline_model()
    core_size = CORE_SECONDS * rate
    context = CONTEXT_SECONDS * rate
    result = []
    for core_start in range(0, frames, core_size):
        core_end = min(core_start + core_size, frames)
        window_start = max(0, core_start - context)
        window_end = min(frames, core_end + context)
        window_duration = (window_end - window_start) / rate
        if not 4 <= window_duration <= 60:
            raise ValueError(
                "Window duration outside the frozen model's supported range"
            )
        response = _predict_window(model, path, window_start / rate, window_duration)
        events = response["events"]
        review = response["review"]["events"]
        if not events or len(events) != len(review):
            raise ValueError("Model returned missing events or margins")
        previous = 0.0
        for index, (event, confidence) in enumerate(zip(events, review, strict=True)):
            start, end = float(event["start"]), float(event["end"])
            margin = float(confidence["margin"])
            chord = event["chord"]
            if (
                not all(map(math.isfinite, (start, end, margin)))
                or not isinstance(chord, str)
                or not chord
                or confidence["index"] != index
                or end <= start
                or abs(start - previous) > 1e-8
                or end > window_duration + 1e-8
            ):
                raise ValueError("Model returned an invalid window timeline or margin")
            previous = end
            left = max((window_start / rate) + start, core_start / rate)
            right = min((window_start / rate) + end, core_end / rate)
            if right <= left:
                continue
            if result:
                gap = left - result[-1]["end"]
                if abs(gap) > 1e-8:
                    raise ValueError("Transcribed windows have a gap or overlap")
                left = result[-1]["end"]
            if result and result[-1]["chord"] == chord:
                old = result[-1]
                old_duration = old["end"] - old["start"]
                added_duration = right - left
                old["margin"] = (
                    old["margin"] * old_duration + margin * added_duration
                ) / (old_duration + added_duration)
                old["end"] = right
            else:
                result.append(dict(start=left, end=right, chord=chord, margin=margin))
        if abs(previous - window_duration) > 1e-8:
            raise ValueError("Model did not cover its complete window")
        if not result or abs(result[-1]["end"] - core_end / rate) > 1e-8:
            raise ValueError("Model did not cover the complete window core")
    if (
        not result
        or result[0]["start"] != 0.0
        or abs(result[-1]["end"] - frames / rate) > 1e-8
    ):
        raise ValueError("Model did not cover the full recording")
    result[-1]["end"] = frames / rate
    return result
