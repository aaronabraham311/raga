from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from evals.spending.schemas import (
    ExperimentAllowance,
    SpendingPolicy,
    SpendingQuote,
    VerifiedCharge,
)


@dataclass
class SyntheticAuthority:
    maximum_usd: Decimal = Decimal("0.006")
    available_usd: Decimal | None = Decimal("10")
    key_remaining_usd: Decimal | None = Decimal("10")
    age_s: int = 0
    bounded: bool = True
    provider_override: str | None = None
    sandbox_cost: Decimal | None = Decimal("0.002")
    price_identity: str = "fixed-synthetic-pricing"

    def model_quote(self, request, max_output_tokens):
        now = datetime.now(UTC)
        return SpendingQuote(
            model=request.route.model,
            provider=self.provider_override or request.route.provider,
            account_scope="synthetic-provider-account",
            observed_at=now - timedelta(seconds=self.age_s),
            expires_at=now + timedelta(seconds=60),
            maximum_usd=self.maximum_usd,
            available_usd=self.available_usd,
            key_remaining_usd=self.key_remaining_usd,
            all_costs_bounded=self.bounded,
            source="synthetic complete input/audio/output/reasoning/fee bound",
            price_identity=self.price_identity,
            max_output_tokens=max_output_tokens,
        )

    def sandbox_quote(self, request):
        now = datetime.now(UTC)
        return SpendingQuote(
            model="modal/sandbox",
            provider="Modal",
            account_scope="synthetic-sandbox-account",
            observed_at=now,
            expires_at=now + timedelta(seconds=60),
            maximum_usd=Decimal("0.003"),
            available_usd=Decimal("10"),
            key_unlimited=True,
            all_costs_bounded=True,
            source="synthetic bounded sandbox and creation cost",
            price_identity="fixed-synthetic-sandbox",
            lifetime_seconds=request.route.wall_time_s,
            cpu_cores=2,
            memory_mib=2048,
        )

    def sandbox_receipt(self, reservation_id):
        return (
            VerifiedCharge(
                v=1,
                reservation_id=reservation_id,
                amount_usd=self.sandbox_cost,
                receipt_id="synthetic-sandbox-receipt-" + reservation_id,
                source="synthetic sandbox ledger",
            )
            if self.sandbox_cost is not None
            else None
        )


def policy_for(plans, *, total="0.01", per_experiment="0.01", sandbox=None):
    return SpendingPolicy(
        v=1,
        model_usd=Decimal(total),
        experiments=tuple(
            ExperimentAllowance(
                experiment_id=plan.experiment_id,
                model_usd=Decimal(per_experiment),
            )
            for plan in plans
        ),
        sandbox_usd=Decimal(sandbox) if sandbox is not None else None,
    )
