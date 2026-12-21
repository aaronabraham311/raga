"""Experimental sequence decoding over template similarities, not probabilities."""

import math


def decode(scores, penalty=0.1):
    """Maximize sum of block similarities minus penalty per changed label."""
    if not math.isfinite(penalty) or penalty < 0:
        raise ValueError("Transition penalty must be finite and nonnegative.")
    if not scores:
        return []
    labels = sorted(scores[0])
    if not labels or any(set(row) != set(labels) for row in scores):
        raise ValueError("Every block must score the same nonempty vocabulary.")
    if any(not math.isfinite(value) for row in scores for value in row.values()):
        raise ValueError("Scores must be finite.")
    previous = dict(scores[0])
    pointers = []
    for row in scores[1:]:
        current, back = {}, {}
        for label in labels:
            best = max(labels, key=lambda old: previous[old] - penalty * (old != label))
            current[label] = previous[best] + row[label] - penalty * (best != label)
            back[label] = best
        pointers.append(back)
        previous = current
    path = [max(labels, key=previous.get)]
    for back in reversed(pointers):
        path.append(back[path[-1]])
    return list(reversed(path))
