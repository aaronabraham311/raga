import json
import math
from itertools import pairwise

from mir_eval import chord

from evals.scorers.chord_labels import prediction_label

# Heuristics, not an evaluation metric: <=150 ms changed label-time is stable;
# scores within 0.002 are flat. Three stable transitions or two full cycles
# supply chart evidence. Query spans repeat at >=80% intersection-over-union,
# with identical tool, speed and non-time target parameters.
STABLE_SECONDS = 0.15
SCORE_EPSILON = 0.002
QUERY_IOU = 0.8


def _label(value):
    normalized = prediction_label(value)
    if normalized == "X":
        return ("literal", value)
    root, bitmap, bass = chord.encode(normalized, reduce_extended_chords=False)
    return (int(root), tuple(int(x) for x in bitmap), int(bass))


def _changed(left, right):
    boundaries = sorted(
        {float(e[k]) for seq in (left, right) for e in seq for k in ("start", "end")}
    )
    total = 0.0
    for start, end in pairwise(boundaries):
        mid = (start + end) / 2
        labels = []
        for seq in (left, right):
            event = next((e for e in seq if e["start"] <= mid < e["end"]), None)
            labels.append(_label(event["chord"]) if event else None)
        if labels[0] != labels[1]:
            total += end - start
    return total


def _queries(turn):
    return [
        a
        for a in turn
        if isinstance(a, dict) and a.get("tool") not in (None, "revise", "submit")
    ]


def _same_query(a, b):
    if a.get("tool") != b.get("tool") or a.get("speed", 1) != b.get("speed", 1):
        return False
    ignored = {"start", "end", "speed", "heard"}

    def target(action):
        return json.dumps(
            {k: v for k, v in action.items() if k not in ignored},
            sort_keys=True,
            default=str,
        )

    if target(a) != target(b):
        return False
    if a.get("tool") == "feedback":
        return True
    try:
        a0, a1, b0, b1 = (
            float(a["start"]),
            float(a["end"]),
            float(b["start"]),
            float(b["end"]),
        )
    except KeyError, TypeError, ValueError:
        return False
    if not all(math.isfinite(x) for x in (a0, a1, b0, b1)) or a1 <= a0 or b1 <= b0:
        return False
    intersection = max(0, min(a1, b1) - max(a0, b0))
    return intersection / (max(a1, b1) - min(a0, b0)) >= QUERY_IOU


def progress(
    history: list[list[dict]], scores: list[float], actions: list[list[dict]]
) -> dict:
    if not history or len(scores) != len(history) or len(actions) != len(history) - 1:
        raise ValueError(
            "Expected one score per chart and one action list per completed turn"
        )
    if not all(math.isfinite(float(s)) for s in scores):
        raise ValueError("Scores must be finite")
    changed = _changed(history[-2], history[-1]) if len(history) >= 2 else 0.0
    latest = _queries(actions[-1]) if actions else []
    previous = _queries(actions[-2]) if len(actions) >= 2 else []
    repeats = sum(any(_same_query(a, b) for b in previous) for a in latest)
    novel_query = bool(latest) and repeats < len(latest)
    stable = len(history) >= 4 and all(
        _changed(a, b) <= STABLE_SECONDS for a, b in pairwise(history[-4:])
    )
    score_flat = (
        len(scores) >= 4 and max(scores[-4:]) - min(scores[-4:]) <= SCORE_EPSILON
    )
    oscillating = (
        len(history) >= 5
        and all(
            _changed(history[-i], history[-i - 2]) <= STABLE_SECONDS for i in (1, 2, 3)
        )
        and _changed(history[-1], history[-2]) > STABLE_SECONDS
        and max(scores[-5:]) - min(scores[-5:]) <= SCORE_EPSILON
    )
    repeat_stall = (
        len(actions) >= 3
        and bool(latest)
        and repeats == len(latest)
        and changed <= STABLE_SECONDS
        and len(scores) >= 3
        and max(scores[-3:]) - min(scores[-3:]) <= SCORE_EPSILON
    )
    # Allow a new experiment without warning on the third stable turn. If
    # several different checks leave the chart unchanged, report that too.
    if novel_query:
        stable = (
            stable
            and len(history) >= 5
            and _changed(history[-5], history[-4]) <= STABLE_SECONDS
            and max(scores[-5:]) - min(scores[-5:]) <= SCORE_EPSILON
        )
    if oscillating:
        message = "The chart is alternating between similar versions without a meaningful score change; consider resolving the remaining disagreement or submitting."
    elif stable and score_flat:
        message = "The chart and score have remained stable across multiple checks; consider submitting if further checks are unlikely to help."
    elif repeat_stall:
        message = "The latest queries repeat the previous turn without meaningful chart or score change; consider a different check or submitting."
    else:
        message = "No sustained convergence detected; continue or submit based on the evidence."
    return dict(
        message=message,
        stalled=bool(oscillating or (stable and score_flat) or repeat_stall),
        changed_seconds=changed,
        repeat_queries=repeats,
    )
