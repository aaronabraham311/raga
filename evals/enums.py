from enum import StrEnum


class DatasetSplit(StrEnum):
    DEVELOPMENT = "development"
    HELD_OUT = "held_out"


class ReferenceExclusion(StrEnum):
    UNKNOWN = "unknown"
    EXCLUDED = "excluded"


class ScorerKind(StrEnum):
    CHORDS = "chords"
    MELODY = "melody"
    NOTES = "notes"


class ExperimentMode(StrEnum):
    PREVIEW = "preview"
    RUN = "run"
    REPLAY = "replay"
    SCORE_ONLY = "score-only"


class ExecutionKind(StrEnum):
    PROVIDER = "provider"
    OFFLINE_MOCK = "offline_mock"
    LOCAL_BASELINE = "local_baseline"


class TrialStatus(StrEnum):
    PLANNED = "planned"
    COMPLETE = "complete"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class ExperimentStop(StrEnum):
    PLANNED = "planned"
    FINISHED = "finished"
    BUDGET_LIMIT = "budget_limit"
    RECONCILIATION_REQUIRED = "reconciliation_required"
    TRIAL_LIMIT = "trial_limit"
    ROUTE_CHANGED = "route_changed"


class InferenceBudgetLevel(StrEnum):
    LOW = "low"
    MIDDLE = "middle"
    HIGH = "high"


class InferenceLimit(StrEnum):
    OUTPUT_TOKENS = "output_tokens"
    TURNS = "turns"
    TOOL_CALLS = "tool_calls"
    WALL_TIME = "wall_time"


class PilotSystem(StrEnum):
    MODEL = "model"
    BTC = "btc"
    CHORDFORMER = "chordformer"
    NOTE_BASELINE = "note-baseline"
