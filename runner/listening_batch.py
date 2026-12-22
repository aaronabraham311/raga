import io
import wave
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Lock

from runner.listening_tools import inspect_clip
from runner.revision import _pairs

_INVALID_ACTION = (
    TypeError,
    ValueError,
    KeyError,
    OverflowError,
    IndexError,
    wave.Error,
    EOFError,
)
_MAX_LOCAL_WORKERS = 4


def _invalid(exc: Exception) -> str:
    return f"Invalid command. {str(exc)[:230]}. Please correct it or use another tool."


def _clock(wav: bytes) -> tuple[int, int]:
    with wave.open(io.BytesIO(wav)) as source:
        return source.getnframes(), source.getframerate()


def execute_batch(
    wav: bytes,
    events: list[dict],
    actions: list[dict],
    *,
    native: bool,
    overlay: Callable[[bytes, list[dict]], bytes],
    consult: Callable[[str, bytes], str],
    original: list[dict] | None = None,
    feedback: dict | None = None,
) -> list[tuple[str, bytes | None]]:
    """Prepare bounded observations concurrently; delegate audio on the caller thread."""
    if not actions:
        return []

    chart = deepcopy(events)
    commands = deepcopy(actions)
    mix_lock = Lock()
    mixed_wav: bytes | None = None
    mix_error: Exception | None = None

    def mixed_audio() -> bytes:
        nonlocal mixed_wav, mix_error
        with mix_lock:
            if mix_error is not None:
                raise mix_error
            if mixed_wav is None:
                try:
                    sample = overlay(wav, deepcopy(chart))
                    original_count, original_rate = _clock(wav)
                    mixed_count, mixed_rate = _clock(sample)
                    if original_count * mixed_rate != mixed_count * original_rate:
                        raise ValueError(
                            "Synthetic mix must preserve the original duration"
                        )
                    mixed_wav = sample
                except Exception as exc:
                    mix_error = exc
                    raise
            return mixed_wav

    def prepare(action: dict) -> tuple[str, bytes | None, str | None]:
        try:
            if not isinstance(action, dict):
                raise ValueError("Listening action must be a JSON object")
            tool = action.get("tool")
            if tool == "help":
                return (
                    "You can keep working and request any of the tools listed in the instructions. Supply start and end in original seconds. Use consult with a question for an independent listener or feedback for possible acoustic issues. Use ab for an A/B comparison.",
                    None,
                    None,
                )
            if tool == "feedback" and feedback is not None:
                issues = feedback["issues"] or ["No clear mismatch detected."]
                return (
                    "Possible acoustic issues (approximate): " + " ".join(issues),
                    None,
                    None,
                )
            if tool == "ab" and original is not None:
                from runner.audition import audition

                note, pair = audition(wav, original, chart, action, overlay=overlay)
                if native:
                    return note, pair, None
                question = action.get(
                    "question",
                    "What clashes with the source? Which fits better and where?",
                )
                return (
                    note,
                    pair,
                    f"{note} {question} Report concise musical observations at absolute source times.",
                )
            if tool not in ("mix", "consult"):
                if tool == "beats" and "start" not in action and "end" not in action:
                    count, rate = _clock(wav)
                    action = {**action, "start": 0, "end": count / rate}
                description, audio = inspect_clip(wav, chart, action, audio=native)
                return description, audio, None

            count, rate = _clock(wav)
            start = action.get("start", 0)
            end = action.get("end", count / rate)
            query = dict(tool="listen", start=start, end=end)
            # Validate the crop on the source itself before rendering a mix or
            # forwarding an excerpt to an advisor.
            description, excerpt = inspect_clip(wav, chart, query, audio=True)
            if tool == "mix":
                description, excerpt = inspect_clip(
                    mixed_audio(), chart, query, audio=True
                )
            if excerpt is None:
                raise ValueError("No valid audio returned for this interval")
            if tool == "mix" and native:
                return "Synthetic mix. " + description, excerpt, None

            question = (
                "Listen for clashes between this recording and a synthetic guide from the proposed chart. Name any likely errors."
                if tool == "mix"
                else str(action.get("question", "Check chords and change times."))
            )
            request = (
                f"This is seconds {start} to {end} of a longer recording. "
                f"Report absolute times from its start. {question} "
                "Reply with concise measured musical observations only. Do not invent details."
            )
            if tool == "mix":
                request += " Guide chart " + _pairs(chart)
            return description, excerpt, request
        except _INVALID_ACTION as exc:
            return _invalid(exc), None, None
        except Exception as exc:
            return f"Local listening tool failed ({type(exc).__name__}).", None, None

    results = []
    with ThreadPoolExecutor(max_workers=min(_MAX_LOCAL_WORKERS, len(commands))) as pool:
        futures = [pool.submit(prepare, action) for action in commands]
        for future in futures:
            description, audio, request = future.result()
            if request is not None:
                assert audio is not None
                try:
                    description, audio = "Second ear: " + consult(request, audio), None
                except _INVALID_ACTION as exc:
                    description, audio = _invalid(exc), None
                except (RuntimeError, OSError) as exc:
                    description, audio = (
                        f"Advisor tool failed ({type(exc).__name__}).",
                        None,
                    )
            results.append((description, audio))
    return results
