import hashlib
from collections.abc import Generator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import NoReturn

from evals.enums import ExperimentStop
from evals.persistence import replace_private, save_private
from evals.registry import ExperimentRegistry
from evals.schemas import TrialRequest
from evals.spending.authority import BudgetAuthority
from evals.spending.enums import ExpenseKind, ReservationStatus, SpendingStop
from evals.spending.modal_costs import experiment_tag
from evals.spending.parsers import (
    parse_spending_policy,
    parse_spending_state,
    parse_verified_charge,
)
from evals.spending.schemas import (
    SpendingPolicy,
    SpendingQuote,
    SpendingReport,
    SpendingReservation,
    SpendingState,
    SpendingTotals,
    VerifiedCharge,
)
from runner.enums import TraceEventKind
from runner.parsers import parse_trace_events
from runner.schemas import ModelUsage, TranscriptionTurn

MAX_OUTSTANDING_RECEIPTS = 4


class SpendingBlocked(Exception):
    def __init__(self, reason: SpendingStop, message: str) -> None:
        self.reason = reason
        super().__init__(message)


@dataclass(frozen=True)
class ActiveSpending:
    guard: QueueSpendingGuard
    experiment_id: str


ACTIVE_SPENDING: ContextVar[ActiveSpending | None] = ContextVar(
    "raga_queue_spending", default=None
)


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _committed(entry: SpendingReservation) -> Decimal:
    if entry.status == ReservationStatus.SETTLED:
        assert entry.amount_usd is not None
        return entry.amount_usd
    assert entry.quote.maximum_usd is not None
    return entry.quote.maximum_usd


def _totals(entries: tuple[SpendingReservation, ...], limit: Decimal) -> SpendingTotals:
    settled = sum(
        (_committed(e) for e in entries if e.status == ReservationStatus.SETTLED),
        Decimal(0),
    )
    reserved = sum(
        (_committed(e) for e in entries if e.status != ReservationStatus.SETTLED),
        Decimal(0),
    )
    return SpendingTotals(
        settled_usd=settled,
        reserved_usd=reserved,
        remaining_usd=limit - settled - reserved,
        unresolved=sum(e.status == ReservationStatus.DISPATCHED for e in entries),
    )


class QueueSpendingGuard:
    def __init__(
        self,
        root: Path,
        queue_sha256: str,
        policy: SpendingPolicy,
        authority: BudgetAuthority,
        *,
        registry: ExperimentRegistry,
        receipt_pool: ThreadPoolExecutor | None = None,
    ) -> None:
        if registry.lock is None:
            raise ValueError("spending requires the shared experiment registry lock")
        self.registry = registry
        self.root = root.resolve()
        self.policy = parse_spending_policy(policy.model_dump_json())
        self.authority = authority
        self.live_sandboxes: set[str] = set()
        self.receipt_pool = receipt_pool
        self.pending: dict[str, Future[VerifiedCharge | None]] = {}
        self.path = self.root / "spending-state.json"
        policy_path = self.root / "spending-policy.json"
        existing_policy = policy_path.exists()
        try:
            save_private(policy_path, policy.model_dump_json(indent=2))
        except FileExistsError:
            if parse_spending_policy(policy_path.read_bytes()) != policy:
                raise ValueError(
                    "spending policy changed; resume the approved policy"
                ) from None
        initial = SpendingState(
            v=1,
            queue_sha256=queue_sha256,
            policy_sha256=_digest(policy.model_dump_json().encode()),
        )
        if self.path.exists():
            self.state = parse_spending_state(self.path.read_bytes())
            if (
                self.state.queue_sha256 != initial.queue_sha256
                or self.state.policy_sha256 != initial.policy_sha256
            ):
                raise ValueError("spending ledger differs from frozen queue/policy")
        else:
            if existing_policy or any(
                self.root.glob("experiments/*/attempts/*/*/attempt.json")
            ):
                raise ValueError(
                    "spending ledger missing for previously dispatched queue"
                )
            self.state = initial
            self._save()
        self.reconcile()
        if self.state.stop in (
            SpendingStop.LIMIT,
            SpendingStop.STALE,
            SpendingStop.AUTHORITY,
        ):
            self._stop_clear()

    def _entries(
        self, kind: ExpenseKind, experiment_id: str | None = None
    ) -> tuple[SpendingReservation, ...]:
        return tuple(
            entry
            for entry in self.state.reservations
            if entry.kind == kind
            and (experiment_id is None or entry.experiment_id == experiment_id)
        )

    def report(self) -> SpendingReport:
        return SpendingReport(
            v=1,
            queue_sha256=self.state.queue_sha256,
            model=_totals(self._entries(ExpenseKind.MODEL), self.policy.model_usd),
            sandbox=_totals(self._entries(ExpenseKind.SANDBOX), self.policy.sandbox_usd)
            if self.policy.sandbox_usd is not None
            else None,
            experiments={
                item.experiment_id: _totals(
                    self._entries(ExpenseKind.MODEL, item.experiment_id), item.model_usd
                )
                for item in self.policy.experiments
            },
            stop=self.state.stop,
            message=self.state.message,
            next_action="Reconcile outstanding receipts and refresh verified quotes; do not resend ambiguous calls."
            if self.state.stop
            else "Continue within the frozen policy and fresh authority bounds.",
        )

    def _save(self) -> None:
        if self.registry.lock is None:
            raise ValueError("spending requires the shared experiment registry lock")
        replace_private(self.path, self.state.model_dump_json(indent=2))
        replace_private(
            self.root / "spending-report.json", self.report().model_dump_json(indent=2)
        )

    def _update(self, entry: SpendingReservation) -> None:
        entries = tuple(e for e in self.state.reservations if e.id != entry.id)
        self.state = self.state.model_copy(update={"reservations": (*entries, entry)})
        self._save()

    def record_model_charge(self, charge: VerifiedCharge) -> None:
        entry = next(
            (e for e in self.state.reservations if e.id == charge.reservation_id), None
        )
        if entry is None or entry.kind != ExpenseKind.MODEL:
            raise ValueError("no model reservation for verified charge")
        directory = self.root / entry.attempt / "requests" / str(entry.call_id)
        digest = _digest((directory / "intent.json").read_bytes())
        if digest != entry.intent_sha256:
            raise ValueError("model reconciliation differs from dispatched intent")
        receipt = charge.model_copy(update={"intent_sha256": digest})
        target = directory / "verified-charge.json"
        try:
            save_private(target, receipt.model_dump_json(indent=2))
        except FileExistsError:
            if target.read_text() != receipt.model_dump_json(indent=2):
                raise ValueError(
                    "verified charge already recorded differently"
                ) from None
        self.reconcile()

    def _stop(self, reason: SpendingStop, message: str) -> None:
        if self.state.stop in (SpendingStop.ROUTE_CHANGED, SpendingStop.QUOTE_EXCEEDED):
            return
        self.state = self.state.model_copy(update={"stop": reason, "message": message})
        self._save()

    def _block(self, reason: SpendingStop, message: str) -> NoReturn:
        self._stop(reason, message)
        raise SpendingBlocked(reason, message)

    def stop_reason(self) -> ExperimentStop | None:
        if self.state.stop is None:
            return None
        if self.state.stop == SpendingStop.ROUTE_CHANGED:
            return ExperimentStop.ROUTE_CHANGED
        if self.state.stop in (SpendingStop.LIMIT, SpendingStop.QUOTE_EXCEEDED):
            return ExperimentStop.BUDGET_LIMIT
        return ExperimentStop.RECONCILIATION_REQUIRED

    def _ensure_resolved(self) -> None:
        self.collect_receipts()
        if self.state.stop in (SpendingStop.ROUTE_CHANGED, SpendingStop.QUOTE_EXCEEDED):
            self._block(self.state.stop, self.state.message or "spending incident")
        if any(
            e.status == ReservationStatus.DISPATCHED
            and not (
                e.kind == ExpenseKind.SANDBOX
                and (e.id in self.live_sandboxes or e.id in self.pending)
            )
            for e in self.state.reservations
        ):
            self._block(
                SpendingStop.UNKNOWN,
                "unresolved dispatched expense requires reconciliation",
            )

    def _quote(
        self,
        kind: ExpenseKind,
        request: TrialRequest,
        max_output_tokens: int | None = None,
    ) -> SpendingQuote:
        try:
            quote = (
                self.authority.model_quote(
                    request, max_output_tokens or request.route.max_output_tokens
                )
                if kind == ExpenseKind.MODEL
                else self.authority.sandbox_quote(request)
            )
        except Exception:
            self._block(
                SpendingStop.AUTHORITY, "current price/credit authority unavailable"
            )
        now = datetime.now(UTC)
        age = (now - quote.observed_at).total_seconds()
        if not 0 <= age <= self.policy.max_quote_age_s or now >= quote.expires_at:
            self._block(
                SpendingStop.STALE, "price/credit snapshot is stale or future-dated"
            )
        if (
            not quote.all_costs_bounded
            or quote.maximum_usd is None
            or quote.available_usd is None
            or (not quote.key_unlimited and quote.key_remaining_usd is None)
        ):
            self._block(
                SpendingStop.AUTHORITY,
                "missing complete cost bound or available credit",
            )
        expected = (
            (request.route.model, request.route.provider.casefold())
            if kind == ExpenseKind.MODEL
            else ("modal/sandbox", "modal")
        )
        if (quote.model, quote.provider.casefold()) != expected:
            self._block(
                SpendingStop.ROUTE_CHANGED, "authority route differs from frozen route"
            )
        if kind == ExpenseKind.MODEL and (
            quote.max_output_tokens is None
            or quote.max_output_tokens
            < (max_output_tokens or request.route.max_output_tokens)
        ):
            self._block(
                SpendingStop.AUTHORITY,
                "quote does not cover remaining output/reasoning allowance",
            )
        if kind == ExpenseKind.SANDBOX and (
            quote.lifetime_seconds is None
            or quote.lifetime_seconds < request.route.wall_time_s
            or quote.cpu_cores != 2
            or quote.memory_mib != 2048
        ):
            self._block(
                SpendingStop.AUTHORITY,
                "sandbox quote does not cover frozen hardware/lifetime",
            )
        scopes = {e.quote.account_scope for e in self._entries(kind)}
        if scopes and scopes != {quote.account_scope}:
            self._block(SpendingStop.ROUTE_CHANGED, "billing account scope changed")
        return quote

    def _check(
        self,
        kind: ExpenseKind,
        experiment_id: str,
        quote: SpendingQuote,
        *,
        exclude: str | None = None,
    ) -> None:
        assert quote.maximum_usd is not None and quote.available_usd is not None
        entries = tuple(e for e in self._entries(kind) if e.id != exclude)
        committed = sum((_committed(e) for e in entries), Decimal(0))
        limit = (
            self.policy.model_usd
            if kind == ExpenseKind.MODEL
            else self.policy.sandbox_usd
        )
        if limit is None or committed + quote.maximum_usd > limit:
            self._block(
                SpendingStop.LIMIT,
                f"{kind.value} queue allowance cannot cover next expense",
            )
        if kind == ExpenseKind.MODEL:
            allowances = {a.experiment_id: a.model_usd for a in self.policy.experiments}
            if experiment_id not in allowances:
                self._block(SpendingStop.LIMIT, "experiment has no explicit allowance")
            spent = sum(
                (_committed(e) for e in entries if e.experiment_id == experiment_id),
                Decimal(0),
            )
            if spent + quote.maximum_usd > allowances[experiment_id]:
                self._block(
                    SpendingStop.LIMIT, "experiment allowance cannot cover next call"
                )
        outstanding = sum(
            (_committed(e) for e in entries if e.status != ReservationStatus.SETTLED),
            Decimal(0),
        )
        post_snapshot_spend = sum(
            (
                _committed(e)
                for e in entries
                if e.status == ReservationStatus.SETTLED
                and (e.settled_at is None or e.settled_at >= quote.observed_at)
            ),
            Decimal(0),
        )
        required = (
            quote.maximum_usd
            + outstanding
            + post_snapshot_spend
            + self.policy.reserve_usd
        )
        if required > quote.available_usd or (
            not quote.key_unlimited
            and quote.key_remaining_usd is not None
            and required > quote.key_remaining_usd
        ):
            self._block(
                SpendingStop.LIMIT,
                "account credit or key headroom, net of known post-snapshot charges, is insufficient",
            )

    def preflight(self, request: TrialRequest, experiment_id: str) -> None:
        if len(self.pending) >= MAX_OUTSTANDING_RECEIPTS:
            wait(self.pending.values(), return_when=FIRST_COMPLETED)
        self._ensure_resolved()
        quote = self._quote(ExpenseKind.MODEL, request)
        self._check(ExpenseKind.MODEL, experiment_id, quote)
        self._stop_clear()

    def _stop_clear(self) -> None:
        self.state = self.state.model_copy(update={"stop": None, "message": None})
        self._save()

    @contextmanager
    def activate(self, experiment_id: str) -> Generator[None]:
        token = ACTIVE_SPENDING.set(ActiveSpending(self, experiment_id))
        try:
            yield
        finally:
            ACTIVE_SPENDING.reset(token)

    def _identity(self, kind: ExpenseKind, attempt: Path, call_id: str | None) -> str:
        relative = attempt.resolve().relative_to(self.root).as_posix()
        return _digest(f"{kind.value}:{relative}:{call_id or ''}".encode())

    def reserve_model(
        self,
        request: TrialRequest,
        attempt: Path,
        call_id: str,
        max_output_tokens: int,
        experiment_id: str,
    ) -> None:
        self._ensure_resolved()
        quote = self._quote(ExpenseKind.MODEL, request, max_output_tokens)
        self._check(ExpenseKind.MODEL, experiment_id, quote)
        self._update(
            SpendingReservation(
                id=self._identity(ExpenseKind.MODEL, attempt, call_id),
                kind=ExpenseKind.MODEL,
                experiment_id=experiment_id,
                trial_id=request.trial_id,
                attempt=attempt.resolve().relative_to(self.root).as_posix(),
                call_id=call_id,
                quote=quote,
                status=ReservationStatus.RESERVED,
            )
        )

    def _find(
        self, kind: ExpenseKind, attempt: Path, call_id: str | None
    ) -> SpendingReservation:
        identity = self._identity(kind, attempt, call_id)
        return next(e for e in self.state.reservations if e.id == identity)

    def authorize_model(
        self, request: TrialRequest, attempt: Path, call_id: str
    ) -> None:
        entry = self._find(ExpenseKind.MODEL, attempt, call_id)
        if entry.status != ReservationStatus.RESERVED:
            self._block(
                SpendingStop.UNKNOWN, "request is already dispatched or settled"
            )
        try:
            quote = self._quote(
                ExpenseKind.MODEL, request, entry.quote.max_output_tokens
            )
            if quote.price_identity != entry.quote.price_identity:
                self._block(
                    SpendingStop.ROUTE_CHANGED,
                    "pricing identity changed before transport",
                )
            self._check(ExpenseKind.MODEL, entry.experiment_id, quote, exclude=entry.id)
        except SpendingBlocked:
            self._update(
                entry.model_copy(
                    update={
                        "status": ReservationStatus.SETTLED,
                        "amount_usd": Decimal(0),
                        "settled_at": datetime.now(UTC),
                    }
                )
            )
            raise
        intent = attempt / "requests" / call_id / "intent.json"
        self._update(
            entry.model_copy(
                update={
                    "quote": quote,
                    "status": ReservationStatus.DISPATCHED,
                    "intent_sha256": _digest(intent.read_bytes()),
                }
            )
        )

    def settle_model(
        self, attempt: Path, call_id: str, turn: TranscriptionTurn
    ) -> None:
        entry = self._find(ExpenseKind.MODEL, attempt, call_id)
        if turn.usage.cost_usd is None:
            self._stop(SpendingStop.UNKNOWN, "provider receipt lacks a verified charge")
            return
        directory = attempt / "requests" / call_id
        evidence = next(
            (
                directory / name
                for name in ("verified-charge.json", "turn.json", "response.bin")
                if (directory / name).exists()
            ),
            None,
        )
        amount = Decimal(str(turn.usage.cost_usd))
        self._update(
            entry.model_copy(
                update={
                    "status": ReservationStatus.SETTLED,
                    "amount_usd": amount,
                    "settled_at": datetime.now(UTC),
                    "receipt_file": str(evidence.relative_to(self.root))
                    if evidence
                    else None,
                    "receipt_sha256": _digest(evidence.read_bytes())
                    if evidence
                    else None,
                }
            )
        )
        if entry.quote.maximum_usd is not None and amount > entry.quote.maximum_usd:
            self._stop(
                SpendingStop.QUOTE_EXCEEDED,
                "provider charge exceeded authority's bound; halt and reconcile",
            )
        metadata = turn.model_response
        if metadata is not None and (
            (metadata.model is not None and metadata.model != entry.quote.model)
            or (
                metadata.provider is not None
                and metadata.provider.casefold() != entry.quote.provider.casefold()
            )
        ):
            self._stop(
                SpendingStop.ROUTE_CHANGED,
                "provider receipt returned a different route",
            )

    def start_sandbox(
        self, request: TrialRequest, attempt: Path, experiment_id: str
    ) -> str:
        self._ensure_resolved()
        if len(self.pending) + len(self.live_sandboxes) >= MAX_OUTSTANDING_RECEIPTS:
            self._block(SpendingStop.LIMIT, "sandbox receipt window is full")
        quote = self._quote(ExpenseKind.SANDBOX, request)
        self._check(ExpenseKind.SANDBOX, experiment_id, quote)
        identity = self._identity(ExpenseKind.SANDBOX, attempt, None)
        self._update(
            SpendingReservation(
                id=identity,
                kind=ExpenseKind.SANDBOX,
                experiment_id=experiment_id,
                trial_id=request.trial_id,
                attempt=attempt.resolve().relative_to(self.root).as_posix(),
                quote=quote,
                status=ReservationStatus.DISPATCHED,
            )
        )
        self.live_sandboxes.add(identity)
        return identity

    def sandbox_created(self, identity: str, sandbox_id: str) -> None:
        entry = next(e for e in self.state.reservations if e.id == identity)
        self._update(entry.model_copy(update={"sandbox_id": sandbox_id}))

    def finish_sandbox(self, identity: str) -> None:
        live = identity in self.live_sandboxes
        self.live_sandboxes.discard(identity)
        if self.receipt_pool is not None:
            entry = next(e for e in self.state.reservations if e.id == identity)
            if not self._confirmed_termination(entry):
                self._stop(SpendingStop.UNKNOWN, "sandbox termination unconfirmed")
                return
            if live:
                self.pending[identity] = self.receipt_pool.submit(
                    self.authority.sandbox_receipt, identity
                )
                return
        try:
            receipt = self.authority.sandbox_receipt(identity)
        except Exception:
            receipt = None
        self._settle_sandbox(identity, receipt)

    def _confirmed_termination(self, entry: SpendingReservation) -> bool:
        path = self.root / entry.attempt / "events.jsonl"
        try:
            events = parse_trace_events(path.read_text())
        except OSError, ValueError:
            return False
        created = [e for e in events if e.kind == TraceEventKind.SANDBOX_CREATED]
        closed = [e for e in events if e.kind == TraceEventKind.SANDBOX_TERMINATED]
        return (
            bool(entry.sandbox_id)
            and len(created) == len(closed) == 1
            and (created[0].text or "").startswith(f"sandbox={entry.sandbox_id} ")
            and closed[0].text == "confirmed"
        )

    def collect_receipts(self, *, drain: bool = False) -> None:
        for identity, future in tuple(self.pending.items()):
            if not drain and not future.done():
                continue
            try:
                receipt = future.result()
            except Exception:
                receipt = None
            del self.pending[identity]
            self._settle_sandbox(identity, receipt)

    def _settle_sandbox(self, identity: str, receipt: VerifiedCharge | None) -> None:
        if receipt is None:
            self._stop(
                SpendingStop.UNKNOWN,
                "sandbox charge is unresolved; retain its reserved ceiling",
            )
            return
        if receipt.reservation_id != identity:
            self._stop(
                SpendingStop.AUTHORITY, "sandbox receipt differs from reservation"
            )
            return
        entry = next(e for e in self.state.reservations if e.id == identity)
        target = self.root / entry.attempt / "sandbox-charge.json"
        try:
            save_private(target, receipt.model_dump_json(indent=2))
        except FileExistsError:
            if target.read_text() != receipt.model_dump_json(indent=2):
                raise ValueError("sandbox receipt changed") from None
        self._update(
            entry.model_copy(
                update={
                    "status": ReservationStatus.SETTLED,
                    "amount_usd": receipt.amount_usd,
                    "settled_at": datetime.now(UTC),
                    "receipt_file": str(target.relative_to(self.root)),
                    "receipt_sha256": _digest(target.read_bytes()),
                }
            )
        )
        if (
            entry.quote.maximum_usd is not None
            and receipt.amount_usd > entry.quote.maximum_usd
        ):
            self._stop(
                SpendingStop.QUOTE_EXCEEDED,
                "sandbox charge exceeded its authority bound",
            )

    def reconcile(self) -> None:
        from evals.requests import RequestArchive

        known = set()
        for entry in tuple(self.state.reservations):
            attempt = self.root / entry.attempt
            if not attempt.resolve().is_relative_to(self.root):
                raise ValueError("spending attempt path escapes queue archive")
            if entry.receipt_file is not None:
                evidence = self.root / entry.receipt_file
                if (
                    not evidence.resolve().is_relative_to(self.root)
                    or _digest(evidence.read_bytes()) != entry.receipt_sha256
                ):
                    raise ValueError("settled spending evidence is missing or changed")
            if entry.kind == ExpenseKind.MODEL:
                intent = attempt / "requests" / str(entry.call_id) / "intent.json"
                known.add(intent.resolve())
                if entry.intent_sha256 is not None and (
                    not intent.exists()
                    or _digest(intent.read_bytes()) != entry.intent_sha256
                ):
                    raise ValueError("dispatched spending intent is missing or changed")
                if (
                    entry.status == ReservationStatus.SETTLED
                    and entry.receipt_file is not None
                ):
                    turn = RequestArchive(intent.parent).load_turn()
                    if (
                        turn is None
                        or turn.usage.cost_usd is None
                        or Decimal(str(turn.usage.cost_usd)) != entry.amount_usd
                    ):
                        raise ValueError(
                            "settled amount differs from durable provider receipt"
                        )
                if entry.status == ReservationStatus.RESERVED:
                    if intent.exists():
                        archive = RequestArchive(intent.parent)
                        turn = archive.load_turn()
                        if turn is None:
                            turn = TranscriptionTurn(
                                usage=ModelUsage(
                                    input_tokens=0, output_tokens=0, cost_usd=0
                                ),
                                error="unsent reservation cancelled during recovery",
                            )
                            archive.save_turn(turn)
                        self.settle_model(attempt, str(entry.call_id), turn)
                        continue
                    self._update(
                        entry.model_copy(
                            update={
                                "status": ReservationStatus.SETTLED,
                                "amount_usd": Decimal(0),
                                "settled_at": datetime.now(UTC),
                            }
                        )
                    )
                elif entry.status == ReservationStatus.DISPATCHED:
                    if (
                        not intent.exists()
                        or _digest(intent.read_bytes()) != entry.intent_sha256
                    ):
                        raise ValueError(
                            "dispatched spending intent is missing or changed"
                        )
                    turn = RequestArchive(intent.parent).load_turn()
                    if turn is not None:
                        self.settle_model(attempt, str(entry.call_id), turn)
            elif entry.status == ReservationStatus.DISPATCHED:
                self.finish_sandbox(entry.id)
            elif entry.receipt_file is not None:
                receipt = parse_verified_charge(
                    (self.root / entry.receipt_file).read_bytes()
                )
                if (
                    receipt.reservation_id != entry.id
                    or receipt.amount_usd != entry.amount_usd
                ):
                    raise ValueError(
                        "settled amount differs from durable sandbox receipt"
                    )
        for intent in self.root.glob(
            "experiments/*/attempts/*/*/requests/*/intent.json"
        ):
            if intent.resolve() not in known:
                raise ValueError("dispatched request lacks spending reservation")
        if (
            not any(
                e.status == ReservationStatus.DISPATCHED
                for e in self.state.reservations
            )
            and self.state.stop == SpendingStop.UNKNOWN
        ):
            self._stop_clear()


@dataclass
class SandboxAllowance:
    trial_id: str
    experiment_id: str | None
    guard: QueueSpendingGuard | None = None
    identity: str | None = None

    @property
    def tags(self) -> dict[str, str]:
        tags = {"trial_id": self.trial_id}
        if self.experiment_id:
            tags["experiment_id"] = experiment_tag(self.experiment_id)
        if self.identity:
            tags["reservation_id"] = self.identity
        return tags

    def created(self, sandbox_id: str) -> None:
        if self.guard is not None and self.identity is not None:
            self.guard.sandbox_created(self.identity, sandbox_id)


@contextmanager
def sandbox_allowance(
    request: TrialRequest, attempt: Path
) -> Generator[SandboxAllowance]:
    active = ACTIVE_SPENDING.get()
    allowance = SandboxAllowance(
        trial_id=request.trial_id,
        experiment_id=active.experiment_id if active else request.experiment_id,
    )
    if active is not None:
        allowance.guard = active.guard
        allowance.identity = active.guard.start_sandbox(
            request, attempt, active.experiment_id
        )
    try:
        yield allowance
    finally:
        if allowance.guard is not None and allowance.identity is not None:
            allowance.guard.finish_sandbox(allowance.identity)
