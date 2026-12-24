from enum import StrEnum


class Arm(StrEnum):
    REVIEW = "B"
    REFOCUS = "C"


class Decision(StrEnum):
    KEEP = "KEEP"
    REPLACE = "REPLACE"
    INVALID = "INVALID"


class TargetKind(StrEnum):
    MISSED_ONSET = "missed_onset"
    EXTRA_ONSET = "extra_onset"
    TRIAD_DISAGREEMENT = "triad_disagreement"
