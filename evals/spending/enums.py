from enum import StrEnum


class ExpenseKind(StrEnum):
    MODEL = "model"
    SANDBOX = "sandbox"


class ReservationStatus(StrEnum):
    RESERVED = "reserved"
    DISPATCHED = "dispatched"
    SETTLED = "settled"


class SpendingStop(StrEnum):
    LIMIT = "limit"
    UNKNOWN = "unknown"
    STALE = "stale"
    ROUTE_CHANGED = "route_changed"
    QUOTE_EXCEEDED = "quote_exceeded"
    AUTHORITY = "authority"
