from decimal import Decimal
from typing import Annotated

from pydantic import AwareDatetime, Field

from evals.spending.enums import ExpenseKind, ReservationStatus, SpendingStop
from runner.schemas import SchemaModel, VersionedModel


class ExperimentAllowance(SchemaModel):
    experiment_id: str = Field(min_length=1)
    model_usd: Decimal = Field(ge=0)


class SpendingPolicy(VersionedModel):
    model_usd: Decimal = Field(ge=0)
    experiments: Annotated[tuple[ExperimentAllowance, ...], Field(min_length=1)]
    sandbox_usd: Decimal | None = Field(default=None, ge=0)
    reserve_usd: Decimal = Field(default=Decimal(0), ge=0)
    max_quote_age_s: int = Field(default=30, ge=1, le=300)


class SpendingQuote(SchemaModel):
    model: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    account_scope: str = Field(min_length=1)
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    maximum_usd: Decimal | None = Field(ge=0)
    available_usd: Decimal | None = Field(ge=0)
    key_remaining_usd: Decimal | None = Field(default=None, ge=0)
    key_unlimited: bool = False
    all_costs_bounded: bool = False
    source: str = Field(min_length=1)
    price_identity: str = Field(min_length=1)
    max_output_tokens: int | None = Field(default=None, ge=16)
    lifetime_seconds: float | None = Field(default=None, gt=0)
    cpu_cores: float | None = Field(default=None, gt=0)
    memory_mib: int | None = Field(default=None, gt=0)


class VerifiedCharge(VersionedModel):
    reservation_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    amount_usd: Decimal = Field(ge=0)
    receipt_id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    intent_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class AuthoritySnapshot(VersionedModel):
    model_quotes: tuple[SpendingQuote, ...] = ()
    sandbox_quotes: tuple[SpendingQuote, ...] = ()
    receipts: tuple[VerifiedCharge, ...] = ()


class SpendingReservation(SchemaModel):
    id: str = Field(pattern=r"^[0-9a-f]{64}$")
    kind: ExpenseKind
    experiment_id: str = Field(min_length=1)
    trial_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    attempt: str = Field(min_length=1)
    call_id: str | None = None
    quote: SpendingQuote
    status: ReservationStatus
    amount_usd: Decimal | None = Field(default=None, ge=0)
    settled_at: AwareDatetime | None = None
    receipt_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    receipt_file: str | None = None
    intent_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    sandbox_id: str | None = None


class SpendingState(VersionedModel):
    queue_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    policy_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reservations: tuple[SpendingReservation, ...] = ()
    stop: SpendingStop | None = None
    message: str | None = None


class SpendingTotals(SchemaModel):
    settled_usd: Decimal = Field(ge=0)
    reserved_usd: Decimal = Field(ge=0)
    remaining_usd: Decimal
    unresolved: int = Field(ge=0)


class SpendingReport(VersionedModel):
    queue_sha256: str
    model: SpendingTotals
    sandbox: SpendingTotals | None
    experiments: dict[str, SpendingTotals]
    stop: SpendingStop | None
    message: str | None
    next_action: str
