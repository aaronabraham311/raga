import re

from pydantic import ValidationError

from .picked_guitar import RATE
from .schemas import (
    AcceptedPerformance,
    GuitarEvent,
    PerformanceGuide,
    PerformanceSubmission,
)
from .studio_tools import MAX_SCORE_BYTES


def python_program(text):
    # Accept the Python payload only. Do not invoke host-side tools named
    # by an agent or interpret arbitrary XML as a command.
    tool = re.fullmatch(
        r"\s*<tool_call>\s*<function=run_python>\s*(?:<parameter=code>)?(.*?)"
        r"</parameter>\s*</function>\s*</tool_call>\s*",
        text,
        re.DOTALL,
    )
    if tool:
        text = tool.group(1)
    block = re.search(r"(?i)```(?:python3?|py)[ \t]*\n|(?m:^\s*```[ \t]*\n)", text)
    if block:
        text = re.split(r"(?m)^\s*```\s*$", text[block.end() :], maxsplit=1)[0]
    return re.sub(r"^(?:python|run_python)[ \t]*\n", "", text.strip())


_EVENT_FIELDS = (
    "time_seconds",
    "string_number",
    "absolute_fret",
    "duration_seconds",
    "velocity",
)


def _submission_errors(exc: ValidationError) -> str:
    messages = []
    for error in exc.errors(include_url=False, include_input=False):
        loc = error["loc"]
        if loc[:1] == ("events",) and len(loc) >= 2 and isinstance(loc[1], int):
            field = f"events[{loc[1]}]"
            if len(loc) >= 3 and isinstance(loc[2], int) and loc[2] < 5:
                field += f".{_EVENT_FIELDS[loc[2]]}"
        elif error["type"] == "extra_forbidden":
            # Avoid echoing arbitrary field names from untrusted submissions.
            messages.append(
                "Supply only events, capo, guide, measures, chords and sections"
            )
            continue
        elif loc == ("events",) and error["type"] == "missing":
            messages.append("events: Supply timed guitar events")
            continue
        else:
            field = str(loc[0]) if loc else "submission"
        messages.append(f"{field}: {error['msg']}")
    return "; ".join(dict.fromkeys(messages[:5]))


def _check_event_bounds(events: list[GuitarEvent], capo: int, duration: float) -> None:
    for index, (time, string, fret, _, _) in enumerate(events):
        if string != int(string):
            raise ValueError(f"events[{index}].string_number: Must be an integer")
        if fret != int(fret):
            raise ValueError(f"events[{index}].absolute_fret: Must be an integer")
        if time >= duration:
            raise ValueError(
                f"events[{index}].time_seconds: Must be before recording end"
            )
        if fret < capo:
            raise ValueError(
                f"events[{index}].absolute_fret: Fret {fret} below capo {capo}; use absolute frets"
            )


def _check_score_bounds(score: PerformanceGuide, duration: float) -> None:
    for field, spans in (("chords", score.chords), ("sections", score.sections)):
        previous_end = 0.0
        for index, span in enumerate(spans):
            if span.start < previous_end or span.end > duration:
                raise ValueError(
                    f"{field}[{index}]: Require ordered, non-overlapping spans within recording"
                )
            previous_end = span.end
    for index, change in enumerate(score.chords):
        if len(change.chord) > 32:
            raise ValueError(f"chords[{index}]: Chord symbol too long")
        frets, fingers = change.frets, change.fingers
        if frets is None:
            if fingers is not None:
                raise ValueError(f"chords[{index}]: Fingers require frets")
            continue
        if change.chord == "N" or max(frets) < 0 or max(frets) + score.capo > 24:
            raise ValueError(f"chords[{index}]: Invalid voicing for chord or capo")
        if fingers is not None:
            positions = {}
            for fret, finger in zip(frets, fingers, strict=True):
                if (fret > 0) != (finger > 0) or (
                    finger and positions.setdefault(finger, fret) != fret
                ):
                    raise ValueError(f"chords[{index}]: Fingers must match the frets")

    previous_end = 0.0
    for index, measure in enumerate(score.measures):
        if measure.denominator & (measure.denominator - 1):
            raise ValueError(f"measures[{index}].denominator: Must be a power of two")
        if not measure.start < measure.end <= duration:
            raise ValueError(
                f"measures[{index}]: Require start < end <= recording duration"
            )
        if measure.start < previous_end:
            raise ValueError(
                f"measures[{index}]: Measures must be ordered and not overlap"
            )
        previous_end = measure.end


def parse_submission(data: bytes, duration: float) -> PerformanceSubmission:
    if type(duration) not in (int, float) or not 1 / RATE <= duration <= 900:
        raise ValueError("Duration must be at least one sample and at most 900 seconds")
    if len(data) > MAX_SCORE_BYTES:
        raise ValueError("Score too large")
    try:
        submission = PerformanceSubmission.model_validate_json(data)
    except ValidationError as exc:
        raise ValueError(_submission_errors(exc)) from None
    _check_event_bounds(submission.events, submission.capo, duration)
    _check_score_bounds(submission, duration)
    for index, chord in enumerate(submission.chords):
        if chord.frets is not None and chord.fingers is None:
            raise ValueError(
                f"chords[{index}]: Supply fingers for the saved frets, low E to high E; "
                "use 1–4 for fretted strings and 0 for open or muted strings"
            )
    return submission


def parse_accepted_result(data: bytes) -> AcceptedPerformance:
    try:
        result = AcceptedPerformance.model_validate_json(data)
    except ValidationError as exc:
        raise ValueError("Invalid or unsupported accepted performance result") from exc
    _check_event_bounds(result.events, result.score.capo, result.metrics.duration)
    _check_score_bounds(result.score, result.metrics.duration)
    if (
        not len(result.events)
        == result.metrics.valid_notes
        == result.metrics.requested_notes
    ):
        raise ValueError("Accepted performance event count mismatch")
    if result.events != sorted(result.events):
        raise ValueError("Accepted performance events must be in canonical order")
    return result
