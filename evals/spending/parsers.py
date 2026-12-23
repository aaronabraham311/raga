from evals.spending.enums import ExpenseKind, ReservationStatus
from evals.spending.schemas import (
    AuthoritySnapshot,
    SpendingPolicy,
    SpendingState,
    VerifiedCharge,
)


def parse_spending_policy(raw: str | bytes) -> SpendingPolicy:
    policy = SpendingPolicy.model_validate_json(raw, strict=True)
    names = [item.experiment_id for item in policy.experiments]
    if len(set(names)) != len(names):
        raise ValueError("duplicate experiment spending allowance")
    return policy


def parse_spending_state(raw: str | bytes) -> SpendingState:
    state = SpendingState.model_validate_json(raw, strict=True)
    identities = [entry.id for entry in state.reservations]
    if len(set(identities)) != len(identities):
        raise ValueError("duplicate spending reservation")
    for entry in state.reservations:
        if entry.quote.maximum_usd is None:
            raise ValueError("reservation lacks a bounded price")
        if (entry.status == ReservationStatus.SETTLED) != (
            entry.amount_usd is not None
        ):
            raise ValueError("reservation settlement state is inconsistent")
        if entry.kind == ExpenseKind.MODEL and entry.call_id is None:
            raise ValueError("model reservation lacks a call identity")
        if (
            entry.kind == ExpenseKind.MODEL
            and entry.status == ReservationStatus.DISPATCHED
            and entry.intent_sha256 is None
        ):
            raise ValueError("dispatched reservation lacks an intent digest")
    return state


def parse_authority_snapshot(raw: str | bytes) -> AuthoritySnapshot:
    return AuthoritySnapshot.model_validate_json(raw, strict=True)


def parse_verified_charge(raw: str | bytes) -> VerifiedCharge:
    return VerifiedCharge.model_validate_json(raw, strict=True)
