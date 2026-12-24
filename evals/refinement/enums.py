from enum import StrEnum


class Arm(StrEnum):
    REVIEW = "B"
    REFOCUS = "C"


class Decision(StrEnum):
    KEEP = "KEEP"
    REPLACE = "REPLACE"
    INVALID = "INVALID"
