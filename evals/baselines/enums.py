from enum import StrEnum


class BaselineKind(StrEnum):
    SIGNAL = "signal"
    FITTED = "fitted"
    SPARSE = "sparse"
    BTC = "btc"
    CHORDFORMER = "chordformer"
    BASIC_PITCH = "basic_pitch"
    ARCHIVE = "archive"


class NoteSerialization(StrEnum):
    ONNX = "onnx"


class BaselineDevice(StrEnum):
    CPU = "cpu"
