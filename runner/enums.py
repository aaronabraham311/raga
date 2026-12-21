from enum import StrEnum


class TranscriptionTask(StrEnum):
    CHORDS = "chords"
    MELODY = "melody"


class ResultStatus(StrEnum):
    COMPLETE = "complete"
    FAILED = "failed"


class ErrorCode(StrEnum):
    TIMEOUT = "timeout"
    INVALID_PREDICTION = "invalid_prediction"
    EXECUTION_ERROR = "execution_error"
    MODEL_ERROR = "model_error"
