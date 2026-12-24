import argparse
import fcntl
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from decimal import Decimal
from pathlib import Path
from statistics import mean
from uuid import uuid4

from evals.analysis.index import index_run
from evals.enums import DatasetSplit
from evals.manifest import prepare_job, validate_manifest
from evals.parsers import parse_batch_plan, parse_manifest
from evals.schemas import BatchDataset, BatchPlan, DatasetCase
from evals.score import score_attempt
from runner.controller import run_attempt
from runner.enums import AgentInputMode, TraceEventKind
from runner.modal_sandbox import ModalSandbox
from runner.models import DEFAULT_MODEL, ModelAdapter, OpenRouterModel
from runner.sandbox import Sandbox
from runner.schemas import AgentLimits, CompletedResult, FailedResult
from runner.tracing import current_environment, read_attempt, redact, write_private_file


def create_plan(
    roots: Sequence[Path],
    *,
    split: DatasetSplit,
    limit_per_dataset: int,
    model: OpenRouterModel,
    input_mode: AgentInputMode,
    limits: AgentLimits,
) -> BatchPlan:
    if limit_per_dataset < 1:
        raise ValueError("case limit must be positive")
    model.validate_route(
        native_audio=input_mode == AgentInputMode.AUDIO_AND_TOOLS,
        max_output_tokens=limits.max_output_tokens,
    )
    datasets = []
    names = set()
    for root in roots:
        root = root.resolve(strict=True)
        raw = (root / "manifest.json").read_bytes()
        manifest = parse_manifest(raw)
        if manifest.dataset in names:
            raise ValueError(f"duplicate dataset: {manifest.dataset}")
        names.add(manifest.dataset)
        selected = [case.id for case in manifest.cases if case.split == split]
        if not selected:
            raise ValueError(f"no {split} cases in {manifest.dataset}")
        datasets.append(
            BatchDataset(
                root=str(root),
                name=manifest.dataset,
                manifest_sha256=hashlib.sha256(raw).hexdigest(),
                case_ids=tuple(selected[:limit_per_dataset]),
            )
        )
    return BatchPlan(
        v=1,
        datasets=tuple(datasets),
        split=split,
        model=model.name,
        provider=model.provider,
        reasoning_effort=model.reasoning_effort,
        input_mode=input_mode,
        environment=current_environment(),
        limits=limits,
        capabilities=model.capabilities,
    )


def _selected_cases(dataset: BatchDataset, split: DatasetSplit) -> list[DatasetCase]:
    root = Path(dataset.root)
    raw = (root / "manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != dataset.manifest_sha256:
        raise ValueError(f"manifest changed for {dataset.name}")
    manifest = parse_manifest(raw)
    validate_manifest(root, manifest)
    cases = {case.id: case for case in manifest.cases if case.split == split}
    if (
        manifest.dataset != dataset.name
        or len(set(dataset.case_ids)) != len(dataset.case_ids)
        or not set(dataset.case_ids) <= cases.keys()
    ):
        raise ValueError(f"invalid selected cases for {dataset.name}")
    return [cases[case_id] for case_id in dataset.case_ids]


def _attempt_report(
    path: Path,
    batch_root: Path,
    plan: BatchPlan,
    dataset: BatchDataset,
    case: DatasetCase,
) -> dict:
    metadata, events, result = read_attempt(path)
    if (
        metadata.attempt_id != path.name
        or metadata.trial_id != case.id
        or metadata.job.id != case.id
        or metadata.job.task != case.task
        or metadata.dataset != dataset.name
        or metadata.model != plan.model
        or metadata.input_mode != plan.input_mode
        or metadata.environment != plan.environment
    ):
        raise ValueError(f"attempt does not match batch case: {path.name}")
    requests = {
        event.call_id for event in events if event.kind == TraceEventKind.MODEL_REQUEST
    }
    responses = {
        event.call_id: event.usage
        for event in events
        if event.kind == TraceEventKind.MODEL_RESPONSE
    }
    billed = {
        call_id
        for call_id, usage in responses.items()
        if usage is not None and usage.cost_usd is not None
    }
    unknown = sorted(call_id for call_id in requests - billed if call_id is not None)
    usages = [usage for usage in responses.values() if usage is not None]
    known_cost = sum(
        (
            Decimal(str(usage.cost_usd))
            for usage in usages
            if usage.cost_usd is not None
        ),
        Decimal(0),
    )
    cost = None if unknown else known_cost
    reconciliation = batch_root / "reconciliations" / f"{metadata.attempt_id}.json"
    if reconciliation.exists():
        if not unknown:
            raise ValueError("reconciliation for attempt with complete cost data")
        cost = Decimal(reconciliation.read_text())
        if not cost.is_finite() or cost < known_cost:
            raise ValueError("reconciled cost is below reported usage")
    status = "interrupted" if result is None else result.status.value
    report = {
        "attempt_id": metadata.attempt_id,
        "archive": str(path.relative_to(batch_root)),
        "status": status,
        "observed_latency_s": (events[-1].at - metadata.started_at).total_seconds()
        if events
        else 0.0,
        "model_requests": len(requests),
        "input_tokens_reported": sum(usage.input_tokens or 0 for usage in usages),
        "output_tokens_reported": sum(usage.output_tokens or 0 for usage in usages),
        "reported_cost_usd": float(known_cost),
        "cost_usd": None if cost is None else float(cost),
        "requests_missing_cost": unknown,
        "input_usage_complete": sum(usage.input_tokens is not None for usage in usages)
        == len(requests),
        "output_usage_complete": sum(
            usage.output_tokens is not None for usage in usages
        )
        == len(requests),
        "cost_reconciled": reconciliation.exists(),
    }
    if isinstance(result, FailedResult):
        report["error_code"] = result.error.code.value
    if isinstance(result, CompletedResult):
        raw = (Path(dataset.root) / "manifest.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != dataset.manifest_sha256:
            raise ValueError(f"manifest changed for {dataset.name}")
        try:
            evaluation = score_attempt(Path(dataset.root), path)
        except ValueError as exc:
            report["score_error"] = redact(str(exc))
            return report
        report["scorer_config"] = evaluation["references"][0]["config"]
        references = evaluation["references"]
        scores = {}
        for index, reference in enumerate(references):
            identity = reference["reference_id"]
            role = identity.split("-sha256-", 1)[0]
            if len(references) == 1:
                role = "reference"
            elif role not in ("A1", "A2"):
                role = f"reference_{index + 1}"
            scores[role] = {
                "reference_id": identity,
                "metrics": reference["grade"]["metrics"],
            }
        if "best_reference_metrics" in evaluation:
            scores["best_reference"] = {
                "reference_id": evaluation["best_reference_id"],
                "metrics": evaluation["best_reference_metrics"],
            }
        report["scores"] = scores
    return report


def _attempts(
    directory: Path,
    batch_root: Path,
    plan: BatchPlan,
    dataset: BatchDataset,
    case: DatasetCase,
) -> list[dict]:
    if not directory.exists():
        return []
    reports = []
    for path in sorted(directory.iterdir()):
        if not path.is_dir():
            continue
        # AttemptTrace initializes its journal before creating a sandbox or sending requests.
        if not (path / "events.jsonl").exists() and not (path / "result.json").exists():
            continue
        reports.append(_attempt_report(path, batch_root, plan, dataset, case))
    if sum(report["status"] == "complete" for report in reports) > 1:
        raise ValueError(f"multiple completed attempts for {case.id}")
    return reports


def _spent(attempts: Sequence[dict]) -> Decimal:
    return sum(
        (
            Decimal(
                str(
                    attempt["cost_usd"]
                    if attempt["cost_usd"] is not None
                    else attempt["reported_cost_usd"]
                )
            )
            for attempt in attempts
        ),
        Decimal(0),
    )


def _summarize_dataset(cases: list[dict]) -> dict:
    attempts = [attempt for case in cases for attempt in case["attempts"]]
    valid = [attempt for attempt in attempts if "scores" in attempt]
    metrics = defaultdict(lambda: defaultdict(list))
    for attempt in valid:
        for role, score in attempt["scores"].items():
            for metric, value in score["metrics"].items():
                metrics[role][metric].append(value)
    return {
        "selected": len(cases),
        "attempted": sum(bool(case["attempts"]) for case in cases),
        "valid": len(valid),
        "failed": sum(
            bool(case["attempts"])
            and all("scores" not in attempt for attempt in case["attempts"])
            for case in cases
        ),
        "skipped": sum(not case["attempts"] for case in cases),
        "attempt_count": len(attempts),
        "uncertain_cost_attempt_count": sum(
            attempt["cost_usd"] is None for attempt in attempts
        ),
        "known_model_cost_usd": float(_spent(attempts)),
        "total_attempt_duration_s": sum(
            attempt["observed_latency_s"] for attempt in attempts
        ),
        "mean_completed_latency_s": mean(
            attempt["observed_latency_s"] for attempt in valid
        )
        if valid
        else None,
        "macro_metrics": {
            role: {
                metric: {"mean": mean(values), "case_count": len(values)}
                for metric, values in group.items()
            }
            for role, group in metrics.items()
        },
        "cases": cases,
    }


def _save_report(root: Path, report: dict) -> None:
    temporary = root / f".report-{uuid4().hex}.json"
    try:
        write_private_file(
            temporary, json.dumps(report, indent=2, sort_keys=True) + "\n"
        )
        os.replace(temporary, root / "report.json")
        index_run(root)
    finally:
        temporary.unlink(missing_ok=True)


def _reconcile(
    root: Path, attempts: list[dict], reconciliations: dict[str, float]
) -> None:
    by_id = {attempt["attempt_id"]: attempt for attempt in attempts}
    for attempt_id, cost in reconciliations.items():
        attempt = by_id.get(attempt_id)
        if attempt is None or not attempt["requests_missing_cost"]:
            raise ValueError(f"no uncertain request for attempt {attempt_id}")
        if not math.isfinite(cost) or cost < attempt["reported_cost_usd"]:
            raise ValueError("reconciled cost must include all reported usage")
        directory = root / "reconciliations"
        directory.mkdir(mode=0o700, exist_ok=True)
        target = directory / f"{attempt_id}.json"
        try:
            write_private_file(target, str(cost))
        except FileExistsError:
            if Decimal(target.read_text()) != Decimal(str(cost)):
                raise ValueError(
                    "attempt already reconciled with a different cost"
                ) from None
        attempt["cost_usd"] = cost
        attempt["cost_reconciled"] = True


def run_batch(
    root: Path,
    plan: BatchPlan,
    model: ModelAdapter,
    create_sandbox: Callable[[], Sandbox],
    *,
    budget_usd: float,
    estimated_attempt_cost_usd: float,
    execute: bool = False,
    retry_failed: bool = False,
    reconciliations: dict[str, float] | None = None,
) -> dict:
    if not math.isfinite(budget_usd) or budget_usd <= 0:
        raise ValueError("budget must be finite and positive")
    if not math.isfinite(estimated_attempt_cost_usd) or estimated_attempt_cost_usd <= 0:
        raise ValueError("attempt cost estimate must be finite and positive")
    if model.name != plan.model or current_environment() != plan.environment:
        raise ValueError("model or environment does not match batch plan")
    if isinstance(model, OpenRouterModel) and (
        model.provider != plan.provider
        or model.reasoning_effort != plan.reasoning_effort
        or (plan.capabilities is not None and model.capabilities != plan.capabilities)
    ):
        raise ValueError("model routing does not match batch plan")
    if isinstance(model, OpenRouterModel):
        model.validate_route(
            native_audio=plan.input_mode == AgentInputMode.AUDIO_AND_TOOLS,
            max_output_tokens=plan.limits.max_output_tokens,
        )
    elif plan.input_mode == AgentInputMode.AUDIO_AND_TOOLS and not model.supports_audio:
        raise ValueError("selected model does not support native audio")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(
        os.open(root / ".lock", os.O_CREAT | os.O_RDWR, 0o600), "r+"
    ) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("batch is already running") from None
        target = root / "plan.json"
        try:
            write_private_file(target, plan.model_dump_json(indent=2))
        except FileExistsError:
            if parse_batch_plan(target.read_bytes()) != plan:
                raise ValueError(
                    "batch configuration changed; use a new batch directory"
                ) from None

        datasets: dict[str, list[dict]] = {}
        pending: list[tuple[BatchDataset, DatasetCase, Path, list[dict]]] = []
        all_attempts: list[dict] = []
        for index, dataset in enumerate(plan.datasets):
            trace_root = root / "attempts" / str(index)
            selections = []
            datasets[dataset.name] = selections
            for case in _selected_cases(dataset, plan.split):
                attempts = _attempts(trace_root / case.id, root, plan, dataset, case)
                selection = {"case_id": case.id, "attempts": attempts}
                selections.append(selection)
                all_attempts.extend(attempts)
                if not attempts or (
                    retry_failed
                    and all(attempt["status"] != "complete" for attempt in attempts)
                ):
                    pending.append((dataset, case, trace_root, attempts))
        _reconcile(root, all_attempts, reconciliations or {})
        estimate = Decimal(str(estimated_attempt_cost_usd))
        budget = Decimal(str(budget_usd))
        stop_reason = "planned" if not execute else "finished"
        dispatched = 0
        if any(attempt["cost_usd"] is None for attempt in all_attempts):
            stop_reason = "reconciliation_required"
        elif _spent(all_attempts) > budget:
            stop_reason = "budget_limit"
        elif execute:
            for dataset, case, trace_root, attempts in pending:
                if _spent(all_attempts) + estimate > budget:
                    stop_reason = "budget_limit"
                    break
                job, clip = prepare_job(Path(dataset.root), case)
                _, path = run_attempt(
                    job,
                    clip,
                    model,
                    create_sandbox,
                    trace_root=trace_root,
                    trial_id=case.id,
                    limits=plan.limits,
                    dataset=dataset.name,
                    input_mode=plan.input_mode,
                )
                attempt = _attempt_report(path, root, plan, dataset, case)
                attempts.append(attempt)
                all_attempts.append(attempt)
                dispatched += 1
                if attempt["cost_usd"] is None:
                    stop_reason = "reconciliation_required"
                    break
                if _spent(all_attempts) > budget:
                    stop_reason = "budget_limit"
                    break
        remaining = sum(
            not case["attempts"] for cases in datasets.values() for case in cases
        )
        report = {
            "v": 1,
            "stop_reason": stop_reason,
            "budget_usd": budget_usd,
            "estimated_attempt_cost_usd": estimated_attempt_cost_usd,
            "known_model_cost_usd": float(_spent(all_attempts)),
            "estimated_unattempted_cost_usd": float(estimate * remaining),
            "estimated_remaining_cost_usd": float(
                estimate * (len(pending) - dispatched)
            ),
            "spend_basis": "reported and reconciled model cost; excludes sandbox charges",
            "plan": plan.model_dump(mode="json"),
            "datasets": {
                name: _summarize_dataset(cases) for name, cases in datasets.items()
            },
        }
        _save_report(root, report)
        return report


def main() -> None:
    if sys.argv[1:2] in (
        ["plan"],
        ["pilot"],
        ["experiment"],
        ["queue"],
        ["sandbox-costs"],
    ):
        from evals.experiment_cli import main as experiment_main

        experiment_main(sys.argv[1:])
        return
    parser = argparse.ArgumentParser(
        description="Plan or run a resumable local benchmark batch."
    )
    parser.add_argument("batch_root", type=Path)
    parser.add_argument(
        "--dataset",
        type=Path,
        action="append",
        required=True,
        help="Dataset root containing manifest.json; repeat for multiple datasets.",
    )
    parser.add_argument(
        "--split",
        type=DatasetSplit,
        choices=list(DatasetSplit),
        default=DatasetSplit.DEVELOPMENT,
    )
    parser.add_argument("--limit-per-dataset", type=int, default=3)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--provider")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument(
        "--input-mode",
        type=AgentInputMode,
        choices=list(AgentInputMode),
        default=AgentInputMode.TOOLS_ONLY,
    )
    parser.add_argument("--max-turns", type=int, default=8)
    parser.add_argument("--max-output-tokens", type=int, default=8192)
    parser.add_argument(
        "--budget-usd",
        type=float,
        required=True,
        help="Model dispatch budget based on cost estimates; sandbox charges are separate.",
    )
    parser.add_argument(
        "--estimate-usd",
        type=float,
        required=True,
        help="Conservative model cost estimate per attempt, reserved before dispatch.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Dispatch live model and sandbox jobs; default only plans or reports.",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retry each previously failed/interrupted case once if its model cost is known.",
    )
    parser.add_argument(
        "--reconcile",
        action="append",
        default=[],
        metavar="ATTEMPT_ID=TOTAL_USD",
        help="Record verified total model cost for an uncertain attempt after checking provider billing.",
    )
    args = parser.parse_args()
    try:
        if args.execute and not os.environ.get("OPENROUTER_API_KEY"):
            raise ValueError("OPENROUTER_API_KEY is required for live runs")
        model = OpenRouterModel(
            args.model, provider=args.provider, reasoning_effort=args.reasoning_effort
        )
        plan = create_plan(
            args.dataset,
            split=args.split,
            limit_per_dataset=args.limit_per_dataset,
            model=model,
            input_mode=args.input_mode,
            limits=AgentLimits(
                max_turns=args.max_turns, max_output_tokens=args.max_output_tokens
            ),
        )
        reconciliations = {}
        for value in args.reconcile:
            attempt_id, cost = value.split("=", 1)
            if attempt_id in reconciliations:
                raise ValueError("duplicate reconciliation")
            reconciliations[attempt_id] = float(cost)
        report = run_batch(
            args.batch_root,
            plan,
            model,
            ModalSandbox.create,
            budget_usd=args.budget_usd,
            estimated_attempt_cost_usd=args.estimate_usd,
            execute=args.execute,
            retry_failed=args.retry_failed,
            reconciliations=reconciliations,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
