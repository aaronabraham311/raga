from enum import StrEnum


class BaselineKind(StrEnum):
    SIGNAL = "signal"
    FITTED = "fitted"
    SPARSE = "sparse"
    BTC = "btc"
    CHORDFORMER = "chordformer"
    BASIC_PITCH = "basic_pitch"
    RILEY_FL = "riley_fl"
    RILEY_GAPS = "riley_gaps"
    ARCHIVE = "archive"


RILEY_KINDS = (BaselineKind.RILEY_FL, BaselineKind.RILEY_GAPS)
NOTE_KINDS = (BaselineKind.BASIC_PITCH, *RILEY_KINDS)


class NoteSerialization(StrEnum):
    ONNX = "onnx"
    PYTORCH = "pytorch"


class BaselineDevice(StrEnum):
    CPU = "cpu"
