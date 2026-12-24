import fcntl
import io
import math
import os
import wave
from contextlib import nullcontext
from decimal import Decimal
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from evals.analysis.index import index_run
from evals.enums import ExecutionKind, ExperimentMode, ExperimentStop, TrialStatus
from evals.experiment_plan import sha256, trial_ledger, validate_experiment
from evals.manifest import prepare_job
from evals.parsers import parse_experiment_plan
from evals.registry import ExperimentRegistry
from evals.requests import RequestArchive
from evals.resources import collect_resources
from evals.schemas import (
    ExperimentClip,
    ExperimentPlan,
    ExperimentReport,
    ExperimentTrial,
    TrialAttempt,
    TrialGrade,
    TrialReport,
    TrialRequest,
    TrialResponse,
)
from evals.score import score_attempt
from evals.spending.guard import ACTIVE_SPENDING, SpendingBlocked
from evals.transcription import TranscriptionExecutor, recover_response, route_changed
from evals.trial_trace import shareable_trace
from runner.enums import ErrorCode, ResultStatus, TraceEventKind, TranscriptionMode
from runner.schemas import (
    CompletedResult,
    FailedResult,
    ModelUsage,
    TranscriptionError,
    TranscriptionTurn,
)
from runner.tracing import AttemptTrace, read_attempt, redact, write_private_file


class TrialExecutor(Protocol):
    @property
    def execution(self) -> ExecutionKind: ...

    def __call__(self, request: TrialRequest) -> TrialResponse: ...


def _atomic_private(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}")
    try:
        write_private_file(temporary, content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _mute(wav: bytes) -> bytes:
    with wave.open(io.BytesIO(wav), "rb") as source:
        params = source.getparams()
        size = params.nframes * params.nchannels * params.sampwidth
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setparams(params)
        silence_sample = 128 if params.sampwidth == 1 else 0
        target.writeframes(bytes([silence_sample]) * size)
    return output.getvalue()


def _request(
    trial: ExperimentTrial, clip: ExperimentClip, plan: ExperimentPlan
) -> TrialRequest:
    job, wav = prepare_job(Path(clip.root), clip.case)
    if job != clip.job or sha256(wav) != clip.wav_sha256:
        raise ValueError("prepared audio changed before dispatch")
    prompt = next(item for item in clip.prompts if item.condition == trial.condition)
    route = next(item for item in plan.routes if item.model == trial.model)
    evidence_audio = _mute(wav) if prompt.mute_audio else wav
    return TrialRequest(
        experiment_id=trial.experiment_id,
        trial_id=trial.id,
        job=job,
        audio=evidence_audio if prompt.include_audio else None,
        sandbox_audio=evidence_audio
        if prompt.mode
        not in (TranscriptionMode.DIRECT, TranscriptionMode.DIRECT_MULTITURN)
        else None,
        prompt=prompt.text,
        route=route,
        mode=prompt.mode,
    )


def _request_digest(request: TrialRequest) -> str:
    return sha256(
        request.model_dump_json(exclude={"audio", "sandbox_audio"}).encode()
        + b"\0"
        + sha256(request.audio or b"").encode()
        + b"\0"
        + sha256(request.sandbox_audio or b"").encode()
    )


def _grade(path: Path, clip: ExperimentClip, result: CompletedResult) -> TrialGrade:
    evaluation = score_attempt(Path(clip.root), path)
    if any(
        item["config"] != clip.scorer.model_dump(mode="json")
        for item in evaluation["references"]
    ):
        raise ValueError("evaluation does not match frozen scorer settings")
    grade = TrialGrade(
        prediction_sha256=sha256(result.prediction.model_dump_json().encode()),
        metrics={
            item["reference_id"]: item["grade"]["metrics"]
            for item in evaluation["references"]
        },
    )
    _atomic_private(path / "score.json", grade.model_dump_json(indent=2))
    return grade


def _recover_trial_response(path: Path) -> None:
    saved = path / "trial-response.json"
    if not saved.exists() or (path / "result.json").exists():
        return
    response = TrialResponse.model_validate_json(saved.read_bytes())
    _, events, _ = read_attempt(path)
    with AttemptTrace.resume(path) as trace:
        if not any(e.kind == TraceEventKind.MODEL_RESPONSE for e in events):
            trace.record(
                TraceEventKind.MODEL_RESPONSE,
                call_id="model-1",
                usage=response.usage,
                model_response=response.model_response,
            )
        marker = path / "recovered.json"
        if not marker.exists():
            write_private_file(marker, saved.name)
        trace.finish(response.result)


def _read_trial(
    root: Path,
    trial: ExperimentTrial,
    clip: ExperimentClip,
    request: TrialRequest,
    plan: ExperimentPlan,
    mode: ExperimentMode,
) -> TrialReport:
    directory = root / "attempts" / trial.id
    attempts = []
    for path in sorted(directory.iterdir()) if directory.exists() else ():
        if not path.is_dir():
            raise ValueError("unexpected file in trial archive")
        if not (path / "attempt.json").exists() or not (path / "events.jsonl").exists():
            if (path / "result.json").exists() or any(
                path.glob("requests/*/intent.json")
            ):
                raise ValueError(
                    "dispatched attempt is missing initialization evidence"
                )
            continue
        metadata, events, result = read_attempt(path)
        if (
            metadata.trial_id != trial.id
            or metadata.attempt_id != path.name
            or metadata.job != clip.job
            or metadata.dataset != clip.dataset
            or metadata.model != trial.model
            or metadata.environment != plan.environment
            or metadata.input_mode is not None
        ):
            raise ValueError("attempt does not match frozen trial")
        requests = {
            event.call_id
            for event in events
            if event.kind == TraceEventKind.MODEL_REQUEST
        }
        receipt = path / "request.sha256"
        if receipt.exists():
            if receipt.read_text() != _request_digest(request):
                raise ValueError("saved request differs from frozen trial")
        elif requests or any(path.glob("requests/*/intent.json")):
            raise ValueError("attempt is missing its frozen request receipt")
        if mode in (ExperimentMode.RUN, ExperimentMode.SCORE_ONLY) and result is None:
            _recover_trial_response(path)
            metadata, events, result = read_attempt(path)
        archives = (
            [
                RequestArchive(item)
                for item in sorted((path / "requests").iterdir())
                if (item / "intent.json").exists()
            ]
            if (path / "requests").exists()
            else []
        )
        for archive in archives:
            archive.validate(request, path)
        if (
            mode in (ExperimentMode.RUN, ExperimentMode.SCORE_ONLY)
            and result is None
            and archives
        ):
            if recover_response(request, path):
                shared = path / "shareable.json"
                if not shared.exists():
                    write_private_file(
                        shared, shareable_trace(path).model_dump_json(indent=2)
                    )
            metadata, events, result = read_attempt(path)
        requests.update(archive.intent.call_id for archive in archives)
        responses = {
            event.call_id: event.usage
            for event in events
            if event.kind == TraceEventKind.MODEL_RESPONSE
        }
        turns = [
            TranscriptionTurn(
                usage=event.usage or ModelUsage(), model_response=event.model_response
            )
            for event in events
            if event.kind == TraceEventKind.MODEL_RESPONSE
        ]
        for archive in archives:
            turn = archive.load_turn()
            if turn is not None:
                turns.append(turn)
                responses[archive.intent.call_id] = turn.usage
        usages = [usage for usage in responses.values() if usage is not None]
        missing = tuple(
            sorted(
                call_id
                for call_id in requests
                if call_id is not None
                and (
                    (usage := responses.get(call_id)) is None or usage.cost_usd is None
                )
            )
        )
        known_cost = sum(
            (
                Decimal(str(usage.cost_usd))
                for usage in usages
                if usage.cost_usd is not None
            ),
            Decimal(0),
        )
        cost = None if missing else float(known_cost)
        if plan.execution == ExecutionKind.LOCAL_BASELINE:
            if known_cost:
                raise ValueError("local baseline reported a provider charge")
            missing = ()
            cost = 0.0
        reconciliation = root / "reconciliations" / f"{path.name}.json"
        if reconciliation.exists():
            reconciled = Decimal(reconciliation.read_text())
            if not missing or not reconciled.is_finite() or reconciled < known_cost:
                raise ValueError("invalid reconciled cost")
            cost = float(reconciled)
        grade = None
        score_error = None
        if isinstance(result, CompletedResult):
            prediction_hash = sha256(result.prediction.model_dump_json().encode())
            saved_grade = path / "score.json"
            if saved_grade.exists() and mode != ExperimentMode.SCORE_ONLY:
                grade = TrialGrade.model_validate_json(saved_grade.read_bytes())
                if grade.prediction_sha256 != prediction_hash:
                    raise ValueError("grade does not match saved prediction")
            if mode == ExperimentMode.SCORE_ONLY or (
                mode == ExperimentMode.RUN and grade is None
            ):
                try:
                    grade = _grade(path, clip, result)
                except (ValueError, OSError) as exc:
                    score_error = redact(str(exc))
                    grade = None
        attempts.append(
            TrialAttempt(
                resources=collect_resources(path, request)
                if request.mode
                in (TranscriptionMode.AUTONOMOUS, TranscriptionMode.DIRECT_MULTITURN)
                else None,
                id=metadata.attempt_id,
                archive=str(path.relative_to(root)),
                status=TrialStatus.INTERRUPTED
                if result is None
                else TrialStatus(result.status),
                latency_s=(events[-1].at - metadata.started_at).total_seconds()
                if events
                else 0.0,
                model_requests=len(requests),
                reported_cost_usd=float(known_cost),
                cost_usd=cost,
                missing_cost_requests=missing,
                grade=grade,
                score_error=score_error,
                recovered=(path / "recovered.json").exists(),
                route_changed=any(route_changed(request, turn) for turn in turns),
            )
        )
    if sum(attempt.status == TrialStatus.COMPLETE for attempt in attempts) > 1:
        raise ValueError("multiple completed results for trial")
    return TrialReport(
        trial=trial, attempts=tuple(attempts), retry_count=max(0, len(attempts) - 1)
    )


def _spent(reports: list[TrialReport]) -> Decimal:
    return sum(
        (
            Decimal(
                str(
                    attempt.cost_usd
                    if attempt.cost_usd is not None
                    else attempt.reported_cost_usd
                )
            )
            for report in reports
            for attempt in report.attempts
        ),
        Decimal(0),
    )


def _save_report(
    root: Path,
    plan: ExperimentPlan,
    reports: list[TrialReport],
    reason: ExperimentStop,
    dispatched: int,
) -> ExperimentReport:
    complete = sum(
        any(a.status == TrialStatus.COMPLETE for a in r.attempts) for r in reports
    )
    failed = sum(
        bool(r.attempts) and all(a.status != TrialStatus.COMPLETE for a in r.attempts)
        for r in reports
    )
    latencies = [
        a.latency_s
        for r in reports
        for a in r.attempts
        if a.status == TrialStatus.COMPLETE
    ]
    report = ExperimentReport(
        v=1,
        experiment_id=plan.experiment_id,
        plan_sha256=sha256(plan.model_dump_json().encode()),
        stop_reason=reason,
        dispatched=dispatched,
        complete=sum(
            any(a.status == TrialStatus.COMPLETE for a in r.attempts) for r in reports
        ),
        scored=sum(any(a.grade is not None for a in r.attempts) for r in reports),
        known_model_cost_usd=float(_spent(reports)),
        eta_sample_count=len(latencies),
        pending=len(reports) - complete - failed,
        skipped=sum(not r.attempts for r in reports),
        failed=failed,
        unresolved=sum(any(a.cost_usd is None for a in r.attempts) for r in reports),
        recovered=sum(any(a.recovered for a in r.attempts) for r in reports),
        elapsed_s=sum(a.latency_s for r in reports for a in r.attempts),
        estimated_remaining_s=(sum(latencies) / len(latencies))
        * (len(reports) - complete - failed)
        if latencies
        else None,
        trials=tuple(reports),
    )
    _atomic_private(root / "report.json", report.model_dump_json(indent=2))
    index_run(root)
    return report


def _execute(
    root: Path,
    clip: ExperimentClip,
    request: TrialRequest,
    executor: TrialExecutor | TranscriptionExecutor,
) -> None:
    with AttemptTrace(
        root / "attempts",
        request.trial_id,
        clip.job,
        request.route.model,
        dataset=clip.dataset,
    ) as trace:
        write_private_file(trace.path / "request.sha256", _request_digest(request))
        if isinstance(executor, TranscriptionExecutor):
            result = executor.run(request, trace)
            trace.finish(result)
            write_private_file(
                trace.path / "shareable.json",
                shareable_trace(trace.path).model_dump_json(indent=2),
            )
            return
        archive = RequestArchive.create(
            trace.path,
            request,
            "model-1",
            {
                "max_output_tokens": request.route.max_output_tokens,
                "request_digest": _request_digest(request),
            },
        )
        trace.record(
            TraceEventKind.MODEL_REQUEST, call_id="model-1", text=request.prompt
        )
        try:
            archive.authorize_send(request)
            response = executor(request)
        except SpendingBlocked:
            archive.save_turn(TranscriptionTurn(usage=ModelUsage(cost_usd=0)))
            raise
        except Exception as exc:
            if executor.execution == ExecutionKind.LOCAL_BASELINE:
                trace.record(
                    TraceEventKind.MODEL_RESPONSE,
                    call_id="model-1",
                    usage=ModelUsage(input_tokens=0, output_tokens=0, cost_usd=0.0),
                )
            trace.finish(
                FailedResult(
                    v=1,
                    id=clip.job.id,
                    status=ResultStatus.FAILED,
                    error=TranscriptionError(
                        code=ErrorCode.MODEL_ERROR,
                        message=redact(str(exc)) or type(exc).__name__,
                    ),
                )
            )
        else:
            write_private_file(
                trace.path / "trial-response.json", response.model_dump_json(indent=2)
            )
            archive.save_turn(
                TranscriptionTurn(
                    usage=response.usage, model_response=response.model_response
                )
            )
            trace.record(
                TraceEventKind.MODEL_RESPONSE,
                call_id="model-1",
                usage=response.usage,
                model_response=response.model_response,
            )
            trace.finish(response.result)


def run_experiment(
    root: Path,
    plan: ExperimentPlan,
    *,
    mode: ExperimentMode = ExperimentMode.PREVIEW,
    executor: TrialExecutor | TranscriptionExecutor | None = None,
    budget_usd: float | None = None,
    estimated_attempt_cost_usd: float | None = None,
    max_trials: int | None = None,
    retry_failed: bool = False,
    reconciliations: dict[str, float] | None = None,
    registry: ExperimentRegistry | None = None,
) -> ExperimentReport:
    guarded = ACTIVE_SPENDING.get() is not None
    if plan.execution == ExecutionKind.LOCAL_BASELINE:
        if budget_usd is not None or estimated_attempt_cost_usd is not None:
            raise ValueError("local baselines do not accept a provider budget")
        budget_usd = estimated_attempt_cost_usd = 0.0
    if mode == ExperimentMode.RUN and executor is None:
        raise ValueError("run mode requires an explicitly supplied executor")
    if (
        mode == ExperimentMode.RUN
        and not guarded
        and (budget_usd is None or estimated_attempt_cost_usd is None)
    ):
        raise ValueError("run mode requires an explicit budget and cost estimate")
    if executor is not None and executor.execution != plan.execution:
        raise ValueError("executor does not match frozen execution kind")
    if any(
        value is not None
        and (
            not math.isfinite(value)
            or value < 0
            or (
                value == 0
                and plan.execution != ExecutionKind.LOCAL_BASELINE
                and not guarded
            )
        )
        for value in (budget_usd, estimated_attempt_cost_usd)
    ):
        raise ValueError("budget and estimate must be finite and positive")
    if max_trials is not None and max_trials < 1:
        raise ValueError("max_trials must be positive")
    validate_experiment(plan)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    claim = (
        nullcontext(registry)
        if registry is not None
        else ExperimentRegistry()
        if mode == ExperimentMode.RUN
        else nullcontext(None)
    )
    with (
        claim as registration,
        os.fdopen(os.open(root / ".lock", os.O_CREAT | os.O_RDWR, 0o600), "r+") as lock,
    ):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("experiment is already running") from None
        if mode == ExperimentMode.RUN:
            assert registration is not None
            registration.register(plan, root)
        target = root / "plan.json"
        try:
            write_private_file(target, plan.model_dump_json(indent=2))
        except FileExistsError:
            if parse_experiment_plan(target.read_bytes()) != plan:
                raise ValueError(
                    "experiment configuration changed; use a new directory"
                ) from None
        ledger = trial_ledger(plan)
        ledger_content = "".join(trial.model_dump_json() + "\n" for trial in ledger)
        ledger_path = root / "trials.jsonl"
        try:
            write_private_file(ledger_path, ledger_content)
        except FileExistsError:
            if ledger_path.read_text() != ledger_content:
                raise ValueError("saved ledger differs from frozen plan") from None
        clips = {(clip.dataset, clip.case.id): clip for clip in plan.clips}
        reports = [
            _read_trial(
                root,
                trial,
                clips[trial.dataset, trial.case_id],
                _request(trial, clips[trial.dataset, trial.case_id], plan),
                plan,
                mode,
            )
            for trial in ledger
        ]
        attempts = {
            attempt.id: attempt for report in reports for attempt in report.attempts
        }
        for attempt_id, cost in (reconciliations or {}).items():
            attempt = attempts.get(attempt_id)
            if attempt is None or not attempt.missing_cost_requests:
                raise ValueError("no uncertain request for reconciliation")
            if not math.isfinite(cost) or cost < attempt.reported_cost_usd:
                raise ValueError("reconciled cost must include reported usage")
            directory = root / "reconciliations"
            directory.mkdir(mode=0o700, exist_ok=True)
            target = directory / f"{attempt_id}.json"
            try:
                write_private_file(target, str(cost))
            except FileExistsError:
                if Decimal(target.read_text()) != Decimal(str(cost)):
                    raise ValueError(
                        "attempt already reconciled with different cost"
                    ) from None
        if reconciliations:
            reports = [
                _read_trial(
                    root,
                    trial,
                    clips[trial.dataset, trial.case_id],
                    _request(trial, clips[trial.dataset, trial.case_id], plan),
                    plan,
                    ExperimentMode.REPLAY,
                )
                for trial in ledger
            ]
        reason = (
            ExperimentStop.PLANNED
            if mode == ExperimentMode.PREVIEW
            else ExperimentStop.FINISHED
        )
        dispatched = 0
        if mode == ExperimentMode.RUN:
            assert executor is not None
            assert budget_usd is not None
            for index, trial in enumerate(ledger):
                if any(a.route_changed for report in reports for a in report.attempts):
                    reason = ExperimentStop.ROUTE_CHANGED
                    break
                if any(
                    a.cost_usd is None for report in reports for a in report.attempts
                ):
                    reason = ExperimentStop.RECONCILIATION_REQUIRED
                    break
                if _spent(reports) > Decimal(str(budget_usd)):
                    reason = ExperimentStop.BUDGET_LIMIT
                    break
                previous = reports[index].attempts
                if any(a.status == TrialStatus.COMPLETE for a in previous) or (
                    previous
                    and not retry_failed
                    and any(
                        a.model_requests or a.status == TrialStatus.FAILED
                        for a in previous
                    )
                ):
                    continue
                if max_trials is not None and dispatched >= max_trials:
                    reason = ExperimentStop.TRIAL_LIMIT
                    break
                if not guarded and _spent(reports) + Decimal(
                    str(estimated_attempt_cost_usd)
                ) > Decimal(str(budget_usd)):
                    reason = ExperimentStop.BUDGET_LIMIT
                    break
                clip = clips[trial.dataset, trial.case_id]
                request = _request(trial, clip, plan)
                active = ACTIVE_SPENDING.get()
                attempt_started = False
                try:
                    if active is not None:
                        active.guard.preflight(request, plan.experiment_id)
                    attempt_started = True
                    _execute(root, clip, request, executor)
                except SpendingBlocked:
                    dispatched += int(attempt_started)
                    reason = (
                        active.guard.stop_reason() or ExperimentStop.BUDGET_LIMIT
                        if active
                        else ExperimentStop.BUDGET_LIMIT
                    )
                    reports[index] = _read_trial(root, trial, clip, request, plan, mode)
                    break
                dispatched += 1
                reports[index] = _read_trial(root, trial, clip, request, plan, mode)
                _save_report(root, plan, reports, reason, dispatched)
                if active is not None:
                    spending_stop = active.guard.stop_reason()
                    if spending_stop is not None:
                        reason = spending_stop
                        break
            if any(a.cost_usd is None for report in reports for a in report.attempts):
                reason = ExperimentStop.RECONCILIATION_REQUIRED
            elif any(a.route_changed for report in reports for a in report.attempts):
                reason = ExperimentStop.ROUTE_CHANGED
            elif _spent(reports) > Decimal(str(budget_usd)):
                reason = ExperimentStop.BUDGET_LIMIT
        return _save_report(root, plan, reports, reason, dispatched)
