import re
from functools import cache

from mir_eval import chord

# Harte labels for conventional lead-sheet spellings emitted by the runner.
_QUALITIES = {
    "": "maj",
    "M": "maj",
    "major": "maj",
    "maj": "maj",
    "m": "min",
    "min": "min",
    "minor": "min",
    "-": "min",
    "6": "maj6",
    "M6": "maj6",
    "m6": "min6",
    "min6": "min6",
    "maj6": "maj6",
    "7": "7",
    "M7": "maj7",
    "maj7": "maj7",
    "Δ": "maj7",
    "Δ7": "maj7",
    "m7": "min7",
    "min7": "min7",
    "mMaj7": "minmaj7",
    "mM7": "minmaj7",
    "minmaj7": "minmaj7",
    "m7b5": "hdim7",
    "ø": "hdim7",
    "ø7": "hdim7",
    "hdim7": "hdim7",
    "dim": "dim",
    "°": "dim",
    "dim7": "dim7",
    "°7": "dim7",
    "aug": "aug",
    "+": "aug",
    "sus": "sus4",
    "sus2": "sus2",
    "sus4": "sus4",
    "5": "5",
    "9": "9",
    "m9": "min9",
    "min9": "min9",
    "maj9": "maj9",
    "M9": "maj9",
    "11": "11",
    "m11": "min11",
    "min11": "min11",
    "13": "13",
    "m13": "min13",
    "min13": "min13",
    "maj13": "maj13",
    "M13": "maj13",
    "add9": "maj(9)",
    "madd9": "min(9)",
    "add2": "maj(2)",
    "add4": "maj(4)",
    "7sus4": "sus4(b7)",
    "7sus2": "sus2(b7)",
    "7b5": "7(*5,b5)",
    "7#5": "7(*5,#5)",
    "7b9": "7(b9)",
    "7#9": "7(#9)",
    "7#11": "7(#11)",
    "7b13": "7(b13)",
    "aug7": "aug(b7)",
    "m9b5": "hdim7(9)",
}
_BASS_DEGREES = ("1", "b2", "2", "b3", "3", "4", "b5", "5", "b6", "6", "b7", "7")
_LEAD_SHEET = re.compile(r"^([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?$")


@cache
def prediction_label(label: str) -> str:
    if label == "N":
        return label
    match = _LEAD_SHEET.fullmatch(label)
    if match is None:
        return "X"
    root, suffix, bass = match.groups()
    quality = _QUALITIES.get(suffix)
    # The runner permits parenthesized alterations, e.g. C7(b9).
    if quality is None and "(" in suffix:
        base, _, alterations = suffix.partition("(")
        if base in _QUALITIES and "(" not in _QUALITIES[base]:
            quality = f"{_QUALITIES[base]}({alterations}"
    if quality is None:
        return "X"
    normalized = f"{root}:{quality}"
    if bass is not None:
        relative = (
            chord.pitch_class_to_semitone(bass) - chord.pitch_class_to_semitone(root)
        ) % 12
        normalized += f"/{_BASS_DEGREES[relative]}"
    try:
        chord.encode(normalized, reduce_extended_chords=True)
    except chord.InvalidChordException, ValueError:
        return "X"
    return normalized


@cache
def reference_label(label: str) -> str:
    # Stored references use Harte notation. Reject unexpected labels rather than
    # silently dropping their durations from every denominator.
    if label == "X":
        return label
    try:
        chord.encode(label, reduce_extended_chords=True)
    except (chord.InvalidChordException, ValueError) as exc:
        raise ValueError(f"unsupported reference chord: {label}") from exc
    return label


@cache
def triad_key(label: str) -> tuple[int, tuple[int, ...]]:
    root, bitmap, _ = chord.encode(label.split("/")[0])
    return int(root), tuple(int(value) for value in bitmap[:8])
