from pathlib import Path
from typing import Protocol

from evals.schemas import TrialRequest
from evals.spending.parsers import parse_authority_snapshot
from evals.spending.schemas import SpendingQuote, VerifiedCharge


class BudgetAuthority(Protocol):
    def model_quote(
        self, request: TrialRequest, max_output_tokens: int
    ) -> SpendingQuote: ...

    def sandbox_quote(self, request: TrialRequest) -> SpendingQuote: ...

    def sandbox_receipt(self, reservation_id: str) -> VerifiedCharge | None: ...


class FileBudgetAuthority:
    def __init__(self, path: Path) -> None:
        self.path = path

    def model_quote(
        self, request: TrialRequest, max_output_tokens: int
    ) -> SpendingQuote:
        snapshot = parse_authority_snapshot(self.path.read_bytes())
        quotes = [
            quote
            for quote in snapshot.model_quotes
            if quote.model == request.route.model
            and quote.provider.casefold() == request.route.provider.casefold()
            and quote.max_output_tokens is not None
            and quote.max_output_tokens >= max_output_tokens
        ]
        if len(quotes) != 1:
            raise ValueError("one current bounded quote is required for the route")
        return quotes[0]

    def sandbox_quote(self, request: TrialRequest) -> SpendingQuote:
        snapshot = parse_authority_snapshot(self.path.read_bytes())
        quotes = [
            quote
            for quote in snapshot.sandbox_quotes
            if quote.model == "modal/sandbox"
            and quote.provider == "Modal"
            and quote.lifetime_seconds is not None
            and quote.lifetime_seconds >= request.route.wall_time_s
            and quote.cpu_cores == 2
            and quote.memory_mib == 2048
        ]
        if len(quotes) != 1:
            raise ValueError("one bounded sandbox quote is required")
        return quotes[0]

    def sandbox_receipt(self, reservation_id: str) -> VerifiedCharge | None:
        snapshot = parse_authority_snapshot(self.path.read_bytes())
        receipts = [
            item for item in snapshot.receipts if item.reservation_id == reservation_id
        ]
        if len(receipts) > 1:
            raise ValueError("duplicate sandbox receipt")
        return receipts[0] if receipts else None
