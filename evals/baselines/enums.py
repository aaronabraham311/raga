from enum import StrEnum


class BaselineKind(StrEnum):
    SIGNAL = "signal"
    FITTED = "fitted"
    SPARSE = "sparse"
    BTC = "btc"
    CHORDFORMER = "chordformer"
    ARCHIVE = "archive"
