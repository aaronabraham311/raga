from enum import StrEnum


class NarrationTopic(StrEnum):
    DIAGNOSTICS = "guitar diagnostics"
    SUBMISSION = "submission"
    DRAFT = "draft changes"
    REASSESSMENT = "harmony reassessment"
    PITCH_REFERENCE = "pitch reference"
    STRUCTURE = "section structure"
    HARMONY = "harmonic mapping"
    TIMING = "timing"
    DYNAMICS = "entry and dynamics"


class ArrangementStage(StrEnum):
    PREPARING = "preparing"
    ARRANGING = "arranging"
    EXECUTING = "executing"
    EXTRACTING = "extracting"
    LISTENING = "listening"
    RENDERING = "rendering"
    SAVING = "saving"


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


class AgentTool(StrEnum):
    RUN_PYTHON = "run_python"
    SUBMIT = "submit"
    LISTEN = "listen"


class TranscriptionMode(StrEnum):
    DIRECT = "direct"
    PYTHON = "python"
    PYTHON_LISTEN = "python_listen"
    AUTONOMOUS = "autonomous"


class ListeningSource(StrEnum):
    ORIGINAL = "original"
    CANDIDATE = "candidate"


class AgentInputMode(StrEnum):
    TOOLS_ONLY = "tools_only"
    AUDIO_AND_TOOLS = "audio_and_tools"


class TraceEventKind(StrEnum):
    MODEL_REQUEST = "model_request"
    MODEL_RESPONSE = "model_response"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    SUBMISSION = "submission"
    VALIDATION_ERROR = "validation_error"
    SANDBOX_CREATED = "sandbox_created"
    SANDBOX_TERMINATED = "sandbox_terminated"
    FINISHED = "finished"


class RunEnvironment(StrEnum):
    DEVELOPMENT = "development"
    PRODUCTION = "production"


class PerformanceArtifact(StrEnum):
    GUITAR = "guitar.wav"


class AudioFormat(StrEnum):
    WAV = "wav"
    MP3 = "mp3"


class RequestState(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class ProviderDataCollection(StrEnum):
    DENY = "deny"
