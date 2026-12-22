import json
from collections.abc import Callable

from mir_eval import chord

from runner.convergence import _label
from runner.parsers import parse_prediction
from runner.schemas import TranscriptionJob


def _triad(label: tuple) -> tuple | None:
    if len(label) == 2:
        return None
    root, bitmap, _ = label
    if root == -1:
        return ("N",)
    for quality in ("maj", "min"):
        if tuple(chord.QUALITIES[quality][:8]) == bitmap[:8]:
            return root, quality
    return None


def _overlaps(base: list[dict], other: list[dict]):
    cursor = 0
    for event in base:
        durations: dict[tuple, float] = {}
        names = {}
        while cursor < len(other):
            item = other[cursor]
            overlap = min(event["end"], item["end"]) - max(
                event["start"], item["start"]
            )
            if overlap > 0:
                key = _label(item["chord"])
                durations[key] = durations.get(key, 0.0) + overlap
                names.setdefault(key, item["chord"])
            if item["end"] > event["end"]:
                break
            cursor += 1
        yield event, _label(event["chord"]), durations, names


def _validate(job, events):
    parse_prediction(
        job, json.dumps(dict(v=1, task="chords", events=events), allow_nan=False)
    )


def disagreement(job: TranscriptionJob, draft: list[dict], local: list[dict]) -> float:
    """Time fraction without a shared known major/minor triad or shared silence."""
    _validate(job, draft)
    _validate(job, local)
    different = 0.0
    for _, label, durations, _ in _overlaps(draft, local):
        first = _triad(label)
        for key, seconds in durations.items():
            if first is None or _triad(key) != first:
                different += seconds
    return min(1.0, different / job.duration_s)


def preserve_boundaries(
    job: TranscriptionJob, draft: list[dict], revised: list[dict]
) -> list[dict]:
    """Assign each initial interval the label with the most overlap in the revision."""
    _validate(job, draft)
    _validate(job, revised)
    result = []
    for event, label, durations, names in _overlaps(draft, revised):
        longest = max(durations.values())
        tied = [key for key, value in durations.items() if longest - value <= 1e-9]
        symbol = event["chord"] if label in tied else names[tied[0]]
        result.append({**event, "chord": symbol})
    return result


def selective_review(
    job: TranscriptionJob,
    draft: list[dict],
    local: list[dict],
    *,
    review: Callable[[], list[dict]],
) -> list[dict]:
    """Experimental low-cost alternative for clips with reliable first-pass timing."""
    if disagreement(job, draft, local) < 0.20 - 1e-12:
        return [dict(e) for e in draft]
    return preserve_boundaries(job, draft, review())
