from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from decimal import Decimal
from pathlib import Path

from evals.enums import ExecutionKind, ExperimentMode, ExperimentStop
from evals.experiment import TrialExecutor, run_experiment
from evals.experiment_plan import sha256, validate_experiment
from evals.parsers import parse_experiment_plan
from evals.persistence import replace_private, save_private
from evals.registry import ExperimentRegistry
from evals.schemas import ExperimentQueue, QueueReport, QueueSnapshot
from evals.spending.authority import BudgetAuthority
from evals.spending.guard import MAX_OUTSTANDING_RECEIPTS, QueueSpendingGuard
from evals.spending.schemas import SpendingPolicy
from evals.transcription import TranscriptionExecutor


def run_queue(
    config: Path,
    root: Path,
    *,
    mode: ExperimentMode = ExperimentMode.PREVIEW,
    executor: TrialExecutor | TranscriptionExecutor | None = None,
    budget_usd: float | None = None,
    estimated_attempt_cost_usd: float | None = None,
    max_trials: int | None = None,
    retry_failed: bool = False,
    spending_policy: SpendingPolicy | None = None,
    spending_authority: BudgetAuthority | None = None,
    overlap_sandbox_billing: bool = False,
) -> QueueReport:
    if max_trials is not None and max_trials < 1:
        raise ValueError("max_trials must be positive")
    raw = config.read_bytes()
    specification = ExperimentQueue.model_validate_json(raw)
    plans = tuple(
        parse_experiment_plan((config.parent / path).read_bytes())
        for path in specification.plans
    )
    if len({plan.experiment_id for plan in plans}) != len(plans):
        raise ValueError("queue contains duplicate experiment IDs")
    provider_queue = any(plan.execution == ExecutionKind.PROVIDER for plan in plans)
    if (
        mode == ExperimentMode.RUN
        and provider_queue
        and (spending_policy is None or spending_authority is None)
    ):
        raise ValueError(
            "provider queue requires a spending policy and fresh bounded authority; estimates are not enforced limits"
        )
    if spending_policy is not None and {
        item.experiment_id for item in spending_policy.experiments
    } != {plan.experiment_id for plan in plans}:
        raise ValueError(
            "spending allowances must cover exactly the frozen queue experiments"
        )
    if (
        spending_policy is not None
        and budget_usd is not None
        and Decimal(str(budget_usd)) != spending_policy.model_usd
    ):
        raise ValueError("queue budget differs from the frozen spending policy")
    for plan in plans:
        validate_experiment(plan)
        if mode == ExperimentMode.RUN and (
            executor is None or executor.execution != plan.execution
        ):
            raise ValueError("executor does not match frozen execution kind")
    snapshot = QueueSnapshot(v=1, config_sha256=sha256(raw), plans=plans)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (
        ExperimentRegistry() as registry,
        ThreadPoolExecutor(max_workers=MAX_OUTSTANDING_RECEIPTS)
        if overlap_sandbox_billing
        else nullcontext() as receipt_pool,
    ):
        frozen = root / "queue.json"
        try:
            save_private(frozen, snapshot.model_dump_json(indent=2))
        except FileExistsError:
            if QueueSnapshot.model_validate_json(frozen.read_bytes()) != snapshot:
                raise ValueError(
                    "queue configuration changed; resume the original queue"
                ) from None
        guard = (
            QueueSpendingGuard(
                root,
                sha256(snapshot.model_dump_json().encode()),
                spending_policy,
                spending_authority,
                registry=registry,
                receipt_pool=receipt_pool,
            )
            if mode == ExperimentMode.RUN
            and spending_policy is not None
            and spending_authority is not None
            else None
        )
        if mode == ExperimentMode.RUN:
            for plan in plans:
                registry.register(plan, root / "experiments" / plan.experiment_id)
        reports = [
            run_experiment(
                root / "experiments" / plan.experiment_id,
                plan,
                mode=mode
                if mode in (ExperimentMode.REPLAY, ExperimentMode.SCORE_ONLY)
                else ExperimentMode.PREVIEW,
                registry=registry,
            )
            for plan in plans
        ]
        reason = (
            ExperimentStop.PLANNED
            if mode == ExperimentMode.PREVIEW
            else ExperimentStop.FINISHED
        )
        dispatched = 0
        if mode == ExperimentMode.RUN:
            if any(r.unresolved for r in reports):
                reason = ExperimentStop.RECONCILIATION_REQUIRED
            elif any(
                a.route_changed for r in reports for t in r.trials for a in t.attempts
            ):
                reason = ExperimentStop.ROUTE_CHANGED
            for index, plan in enumerate(plans):
                if reason in (
                    ExperimentStop.RECONCILIATION_REQUIRED,
                    ExperimentStop.ROUTE_CHANGED,
                ):
                    break
                if max_trials is not None and dispatched >= max_trials:
                    reason = ExperimentStop.TRIAL_LIMIT
                    break
                if guard is not None:
                    allowance = next(
                        item.model_usd
                        for item in guard.policy.experiments
                        if item.experiment_id == plan.experiment_id
                    )
                    limit = float(allowance)
                elif budget_usd is not None:
                    other_spend = sum(
                        (
                            Decimal(str(report.known_model_cost_usd))
                            for position, report in enumerate(reports)
                            if position != index
                        ),
                        Decimal(0),
                    )
                    limit = float(Decimal(str(budget_usd)) - other_spend)
                    if limit <= 0:
                        reason = ExperimentStop.BUDGET_LIMIT
                        break
                else:
                    limit = None
                with (
                    guard.activate(plan.experiment_id)
                    if guard is not None
                    else nullcontext()
                ):
                    reports[index] = run_experiment(
                        root / "experiments" / plan.experiment_id,
                        plan,
                        mode=mode,
                        executor=executor,
                        budget_usd=limit,
                        estimated_attempt_cost_usd=estimated_attempt_cost_usd,
                        max_trials=max_trials - dispatched
                        if max_trials is not None
                        else None,
                        retry_failed=retry_failed,
                        registry=registry,
                    )
                dispatched += reports[index].dispatched
                reason = reports[index].stop_reason
                if guard is not None:
                    guard.collect_receipts()
                    reason = guard.stop_reason() or reason
                report = QueueReport(
                    v=1, stop_reason=reason, experiments=tuple(reports)
                )
                replace_private(
                    root / "queue-report.json", report.model_dump_json(indent=2)
                )
                if reason != ExperimentStop.FINISHED:
                    break
        if guard is not None:
            guard.collect_receipts(drain=True)
            reason = guard.stop_reason() or reason
        report = QueueReport(v=1, stop_reason=reason, experiments=tuple(reports))
        replace_private(root / "queue-report.json", report.model_dump_json(indent=2))
        return report
