from enum import StrEnum


class EvidenceKind(StrEnum):
    FRESH = "fresh"
    HISTORICAL_REPLAY = "historical_replay"
    MOCK = "mock"
