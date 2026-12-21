from enum import StrEnum


class DatasetSplit(StrEnum):
    DEVELOPMENT = "development"
    HELD_OUT = "held_out"


class ReferenceExclusion(StrEnum):
    UNKNOWN = "unknown"
    EXCLUDED = "excluded"
