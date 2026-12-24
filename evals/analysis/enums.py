from enum import StrEnum


class Format(StrEnum):
    JSON = "json"
    JSONL = "jsonl"
    CSV = "csv"
    SQLITE = "sqlite"


class Evidence(StrEnum):
    FRESH = "fresh"
    REPLAY = "historical_replay"
    MOCK = "mock"
    UNKNOWN = "unknown"
