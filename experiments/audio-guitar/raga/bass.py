"""Experimental bass-aware scores; no trained model or fundamental tracker."""

import math

from .baseline import NOTES

BASS_WEIGHT = 0.25
PENALTY = 0.05


def combine_scores(template_scores, bass_chroma, weight=BASS_WEIGHT):
    """Convex score mixture, falling back to originals when bass is absent.

    Bass template weights root:third:fifth = 2:1:1, normalized for cosine
    similarity. This favors root-position accompaniment and can harm inversions.
    Input bass chroma is L2 normalized, as emitted by estimate().
    """
    if not math.isfinite(weight) or not 0 <= weight <= 1:
        raise ValueError("Bass weight must be between zero and one.")
    if any(not math.isfinite(v) or v < 0 for v in bass_chroma.values()):
        raise ValueError("Bass evidence must be finite and nonnegative.")
    if not any(bass_chroma.values()):
        return dict(template_scores)
    combined = {}
    for label, score in template_scores.items():
        minor = label.endswith("m")
        root = NOTES.index(label[:-1] if minor else label)
        third = (root + (3 if minor else 4)) % 12
        fifth = (root + 7) % 12
        bass_score = (
            2 * bass_chroma[NOTES[root]]
            + bass_chroma[NOTES[third]]
            + bass_chroma[NOTES[fifth]]
        ) / math.sqrt(6)
        combined[label] = (1 - weight) * score + weight * bass_score
    return combined
