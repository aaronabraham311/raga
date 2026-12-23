import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from evals.parsers import parse_saved_response
from evals.persistence import save_bytes, save_private, sync_directory
from evals.registry import ExperimentRegistry
from evals.schemas import (
    ProviderReceipt,
    RequestIntent,
    SavedTranscriptionTurn,
    TrialRequest,
)
from evals.spending.guard import ACTIVE_SPENDING
from evals.spending.parsers import parse_verified_charge
from runner.enums import TranscriptionMode
from runner.schemas import ModelUsage, TranscriptionTurn

MAX_RESPONSE_BYTES = 16 * 1024**2


class RequestArchive:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.intent = RequestIntent.model_validate_json(
            (path / "intent.json").read_bytes()
        )

    @classmethod
    def create(
        cls, attempt: Path, request: TrialRequest, call_id: str, body: dict
    ) -> RequestArchive:
        directory = attempt / "requests" / call_id
        directory.mkdir(mode=0o700, parents=True)
        intent = RequestIntent(
            v=1,
            attempt_id=attempt.name,
            trial_id=request.trial_id,
            call_id=call_id,
            body_sha256=hashlib.sha256(
                json.dumps(body, sort_keys=True).encode()
            ).hexdigest(),
            model=request.route.model,
            provider=request.route.provider,
            direct=request.mode
            in (TranscriptionMode.DIRECT, TranscriptionMode.DIRECT_MULTITURN),
            max_output_tokens=body["max_output_tokens"],
            started_at=datetime.now(UTC),
        )
        active = ACTIVE_SPENDING.get()
        if active is not None:
            active.guard.reserve_model(
                request,
                attempt,
                call_id,
                body["max_output_tokens"],
                active.experiment_id,
            )
        save_private(directory / "intent.json", intent.model_dump_json(indent=2))
        ExperimentRegistry().record_dispatch(directory / "intent.json")
        sync_directory(directory.parent)
        sync_directory(attempt)
        return cls(directory)

    def authorize_send(self, request: TrialRequest) -> None:
        active = ACTIVE_SPENDING.get()
        if active is not None:
            active.guard.authorize_model(
                request, self.path.parent.parent, self.intent.call_id
            )

    def validate(self, request: TrialRequest, attempt: Path) -> None:
        intent = self.intent
        if (
            (
                intent.attempt_id,
                intent.trial_id,
                intent.model,
                intent.provider,
                intent.direct,
            )
            != (
                attempt.name,
                request.trial_id,
                request.route.model,
                request.route.provider,
                request.mode
                in (TranscriptionMode.DIRECT, TranscriptionMode.DIRECT_MULTITURN),
            )
            or self.path.name != intent.call_id
            or intent.max_output_tokens > request.route.max_output_tokens
        ):
            raise ValueError("request archive differs from frozen trial")

    def save_receipt(self, status: int, generation_id: str | None) -> None:
        receipt = ProviderReceipt(v=1, http_status=status, generation_id=generation_id)
        save_private(self.path / "receipt.json", receipt.model_dump_json(indent=2))

    def save_response(self, raw: bytes) -> None:
        save_bytes(self.path / "response.bin", raw)

    def save_turn(self, turn: TranscriptionTurn) -> None:
        record = SavedTranscriptionTurn(
            v=1,
            intent_sha256=hashlib.sha256(
                self.intent.model_dump_json().encode()
            ).hexdigest(),
            turn=turn,
        )
        save_private(self.path / "turn.json", record.model_dump_json(indent=2))
        active = ACTIVE_SPENDING.get()
        if active is not None:
            active.guard.settle_model(
                self.path.parent.parent, self.intent.call_id, turn
            )

    def load_turn(self) -> TranscriptionTurn | None:
        target = self.path / "turn.json"
        if target.exists():
            record = SavedTranscriptionTurn.model_validate_json(target.read_bytes())
            if (
                record.intent_sha256
                != hashlib.sha256(self.intent.model_dump_json().encode()).hexdigest()
            ):
                raise ValueError("saved response does not match request intent")
            return self._reconciled_turn(record.turn)
        raw = self.path / "response.bin"
        if not raw.exists():
            return self._reconciled_turn(None)
        receipt_path = self.path / "receipt.json"
        receipt = (
            ProviderReceipt.model_validate_json(receipt_path.read_bytes())
            if receipt_path.exists()
            else None
        )
        if receipt is not None and receipt.http_status != 200:
            return self._reconciled_turn(None)
        if raw.stat().st_size > MAX_RESPONSE_BYTES:
            return self._reconciled_turn(None)
        return self._reconciled_turn(
            parse_saved_response(
                raw.read_bytes(),
                direct=self.intent.direct,
                generation_id=receipt.generation_id if receipt else None,
            )
        )

    def _reconciled_turn(
        self, turn: TranscriptionTurn | None
    ) -> TranscriptionTurn | None:
        target = self.path / "verified-charge.json"
        if not target.exists():
            return turn
        charge = parse_verified_charge(target.read_bytes())
        if (
            charge.intent_sha256
            != hashlib.sha256((self.path / "intent.json").read_bytes()).hexdigest()
        ):
            raise ValueError("verified charge differs from request intent")
        if turn is None:
            return TranscriptionTurn(
                usage=ModelUsage(cost_usd=float(charge.amount_usd)),
                error="billing reconciled without a recoverable provider response",
            )
        if turn.usage.cost_usd is not None:
            if charge.amount_usd != Decimal(str(turn.usage.cost_usd)):
                raise ValueError("verified charge differs from provider charge")
            return turn
        return turn.model_copy(
            update={
                "usage": turn.usage.model_copy(
                    update={"cost_usd": float(charge.amount_usd)}
                )
            }
        )
