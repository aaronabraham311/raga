import csv
import io
import json
import math
import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from pydantic import TypeAdapter
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection

from evals.archive.database import (
    database_engine,
    results_view,
    upgrade_database,
    validate_database,
)
from evals.archive.enums import EvidenceKind
from evals.archive.models import (
    ArchiveMetadataRecord,
    AttemptRecord,
    BaselineReceiptRecord,
    CallRecord,
    EvaluationRecord,
    EventRecord,
    ExperimentRecord,
    FileRecord,
    MaskRecord,
    ProgramRecord,
    QueueRecord,
    ReferenceRecord,
    ScoreRecord,
    SnapshotRecord,
    TrialRecord,
)
from evals.archive.parsers import validate_evidence_path
from evals.archive.schemas import (
    EvidenceFile,
    ExportManifest,
    ProgramRestore,
    RebuildReport,
)
from evals.archive.store import digest, load_snapshots, read_file
from evals.baselines.schemas import BaselineReceipt
from evals.enums import ExecutionKind, TrialStatus
from evals.experiment_plan import trial_ledger
from evals.parsers import parse_experiment_plan, parse_reference, parse_saved_response
from evals.persistence import replace_private, save_bytes
from evals.schemas import (
    ChordReference,
    ExperimentClip,
    ExperimentPlan,
    ExperimentTrial,
    InferenceResources,
    MelodyReference,
    NotesReference,
    ProviderReceipt,
    QueueSnapshot,
    RequestIntent,
    SavedTranscriptionTurn,
    TranscriptionProgram,
    TrialGrade,
)
from evals.score import scorer_config
from evals.scorers import chords, melody
from evals.spending.enums import ExpenseKind
from evals.spending.parsers import (
    parse_spending_policy,
    parse_spending_state,
    parse_verified_charge,
)
from evals.spending.schemas import SpendingReport, VerifiedCharge
from runner.enums import TraceEventKind
from runner.parsers import (
    parse_attempt,
    parse_result,
    parse_trace_events,
    validate_prediction,
)
from runner.schemas import (
    AttemptMetadata,
    ChordPrediction,
    CompletedResult,
    MelodyPrediction,
    ModelUsage,
    NotesPrediction,
    Prediction,
    TraceEvent,
    TranscriptionResult,
    TranscriptionTurn,
)

SCHEMA_VERSION = "raga-archive-v1"


@dataclass(frozen=True)
class ArchivedPlan:
    prefix: str
    kind: EvidenceKind
    plan: ExperimentPlan


@dataclass(frozen=True)
class ArchivedCall:
    id: str
    intent: RequestIntent | None
    receipt: ProviderReceipt | None
    turn: TranscriptionTurn | None
    usage: ModelUsage | None
    verified_charge: VerifiedCharge | None


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _journal_extends(
    root: Path,
    previous: EvidenceFile,
    current: EvidenceFile,
    inventory: dict[str, EvidenceFile],
) -> bool:
    before, after = read_file(root, previous), read_file(root, current)
    if after.startswith(before):
        return True
    boundary = before.rfind(b"\n") + 1
    committed, tail = before[:boundary], before[boundary:]
    if not tail or not after.startswith(committed):
        return False
    path = current.path.rsplit("/", 1)[0] + f"/journal-tail-{digest(tail)}.txt"
    preserved = inventory.get(path)
    return (
        preserved is not None
        and read_file(root, preserved)
        == tail.decode(errors="backslashreplace").encode()
    )


def _program_extends(root: Path, previous: EvidenceFile, current: EvidenceFile) -> bool:
    before = TranscriptionProgram.model_validate_json(read_file(root, previous))
    after = TranscriptionProgram.model_validate_json(read_file(root, current))
    if before.result is not None:
        return False
    if (
        before.trial_id,
        before.job,
        before.route,
        before.mode,
        before.dependencies,
    ) != (after.trial_id, after.job, after.route, after.mode, after.dependencies):
        return False
    for original, updated in (
        (before.cells, after.cells),
        (before.observations, after.observations),
        (before.model_usage, after.model_usage),
    ):
        if original != updated[: len(original)]:
            return False
    if after.elapsed_s < before.elapsed_s:
        return False
    return before.sandbox_cpu_s is None or (
        after.sandbox_cpu_s is not None and after.sandbox_cpu_s >= before.sandbox_cpu_s
    )


def _merged_evidence(
    root: Path,
) -> tuple[dict[str, EvidenceFile], tuple[ArchivedPlan, ...], tuple[str, ...]]:
    files: dict[str, EvidenceFile] = {}
    plans: dict[str, ArchivedPlan] = {}
    snapshots = load_snapshots(root)
    for _, manifest in snapshots:
        inventory = {item.path: item for item in manifest.files}
        for item in manifest.files:
            previous = files.get(item.path)
            if previous is not None and previous.sha256 != item.sha256:
                if (
                    item.path.endswith(
                        (
                            "/result.json",
                            "/attempt.json",
                            "/intent.json",
                            "/turn.json",
                            "/response.bin",
                            "/receipt.json",
                            "/verified-charge.json",
                            "/sandbox-charge.json",
                            "/trial-response.json",
                            "/request.sha256",
                            "/spending-policy.json",
                        )
                    )
                    or (
                        "/program/" in item.path and item.path.endswith((".py", ".wav"))
                    )
                    or "/baselines/receipts/" in item.path
                ):
                    raise ValueError("write-once attempt or request evidence changed")
                if item.path.endswith("/events.jsonl") and not _journal_extends(
                    root, previous, item, inventory
                ):
                    raise ValueError("attempt event journal was rewritten")
                if item.path.endswith("/program/program.json") and not _program_extends(
                    root, previous, item
                ):
                    raise ValueError(
                        "archived program history was rewritten or truncated"
                    )
            files[item.path] = item
        for experiment in manifest.experiments:
            plan = parse_experiment_plan(
                read_file(root, inventory[f"{experiment.prefix}/plan.json"])
            )
            candidate = ArchivedPlan(experiment.prefix, experiment.kind, plan)
            if plan.experiment_id in plans and plans[plan.experiment_id] != candidate:
                raise ValueError(
                    "experiment identity, provenance or frozen plan changed"
                )
            if plan.execution == ExecutionKind.OFFLINE_MOCK and (
                experiment.kind != EvidenceKind.MOCK
            ):
                raise ValueError(
                    "offline mock cannot be classified as research inference"
                )
            plans[plan.experiment_id] = candidate
    return files, tuple(plans.values()), tuple(item[0] for item in snapshots)


def _read(root: Path, files: dict[str, EvidenceFile], path: str) -> bytes:
    try:
        return read_file(root, files[path])
    except KeyError:
        raise ValueError(f"required evidence is missing: {path}") from None


def _clip(plan: ExperimentPlan, trial: ExperimentTrial) -> ExperimentClip:
    matches = [
        item
        for item in plan.clips
        if item.dataset == trial.dataset and item.case.id == trial.case_id
    ]
    if len(matches) != 1:
        raise ValueError("trial must match one frozen clip")
    return matches[0]


def _validate_manifest(
    root: Path, files: dict[str, EvidenceFile], clip: ExperimentClip
):
    raw = _read(root, files, f"manifests/{clip.manifest_sha256}.json")
    if digest(raw) != clip.manifest_sha256:
        raise ValueError("frozen dataset manifest changed")
    from evals.parsers import parse_manifest

    manifest = parse_manifest(raw)
    if manifest.dataset != clip.dataset or clip.case not in manifest.cases:
        raise ValueError("frozen clip differs from archived dataset manifest")


def _insert_trial(
    db: Connection, archived: ArchivedPlan, trial: ExperimentTrial
) -> None:
    clip = _clip(archived.plan, trial)
    prompt = next(p for p in clip.prompts if p.condition == trial.condition)
    panel = (
        "GuitarSet-accompaniment"
        if clip.dataset == "GuitarSet" and clip.case.recording_id.endswith("_comp")
        else clip.dataset
    )
    refs = tuple(sorted(reference.sha256 for reference in clip.case.references))
    reference_identity = refs[0] if len(refs) == 1 else digest(_json(refs).encode())
    config_json = _json(clip.scorer.model_dump(mode="json"))
    db.execute(
        sa.insert(TrialRecord).values(
            trial_id=trial.id,
            experiment_id=trial.experiment_id,
            sequence=trial.sequence,
            dataset=trial.dataset,
            panel=panel,
            recording_id=trial.recording_id,
            group_id=clip.case.group_id,
            case_id=trial.case_id,
            task=clip.job.task,
            split=clip.case.split,
            wav_sha256=clip.wav_sha256,
            pcm_sha256=clip.case.prepared_pcm_sha256,
            model=trial.model,
            condition=trial.condition,
            repeat=trial.repeat,
            duration_s=clip.job.duration_s,
            scorer=digest(config_json.encode()),
            ref_hash=reference_identity,
            prompt=prompt.text,
            mute_audio=prompt.mute_audio,
            crop_start_frame=clip.case.crop.start_frame,
            crop_end_frame=clip.case.crop.end_frame,
            scorer_json=config_json,
            trial_json=trial.model_dump_json(),
        )
    )


def _events(
    db: Connection,
    owner: str,
    identity: str,
    prediction: Prediction | ChordReference | MelodyReference | NotesReference,
) -> None:
    for index, event in enumerate(prediction.events):
        db.execute(
            sqlite_insert(EventRecord)
            .values(
                owner=owner,
                owner_id=identity,
                event_index=index,
                start_s=event.start,
                end_s=event.end,
                pitch=getattr(event, "midi", None),
                chord=getattr(event, "chord", None),
                data_json=event.model_dump_json(),
            )
            .on_conflict_do_nothing()
        )


def _rescore(
    reference: ChordReference | MelodyReference | NotesReference,
    prediction: Prediction,
    clip: ExperimentClip,
) -> tuple[dict[str, float], str]:
    if isinstance(reference, ChordReference) and isinstance(
        prediction, ChordPrediction
    ):
        score = chords.score_chords(
            reference,
            prediction,
            clip.job.duration_s,
            rich_harmony=clip.dataset.lower() == "guitarset",
        )
        return score.metrics, TypeAdapter(type(score)).dump_json(score).decode()
    if isinstance(reference, MelodyReference) and isinstance(
        prediction, MelodyPrediction
    ):
        score = melody.score_melody(reference, prediction.events, clip.job.duration_s)
        return score.metrics, TypeAdapter(type(score)).dump_json(score).decode()
    if isinstance(reference, NotesReference) and isinstance(
        prediction, NotesPrediction
    ):
        from evals.scorers.notes import score_notes

        score = score_notes(reference, prediction.events, clip.job.duration_s)
        return score.metrics, score.model_dump_json()
    raise ValueError("prediction and reference tasks differ")


def _score_attempt(
    db: Connection,
    root: Path,
    files: dict[str, EvidenceFile],
    path: str,
    clip: ExperimentClip,
    result: CompletedResult,
) -> None:
    config = scorer_config(clip.job.task, clip.dataset)
    if config != clip.scorer:
        raise ValueError("installed scorer differs from frozen scorer version/settings")
    saved_path = f"{path}/score.json"
    saved = (
        TrialGrade.model_validate_json(_read(root, files, saved_path))
        if saved_path in files
        else None
    )
    if saved and saved.prediction_sha256 != digest(
        result.prediction.model_dump_json().encode()
    ):
        raise ValueError("saved grade does not match prediction")
    scorer_hash = digest(_json(config.model_dump(mode="json")).encode())
    for file in clip.case.references:
        raw = _read(root, files, f"labels/{file.sha256}.json")
        if digest(raw) != file.sha256:
            raise ValueError("reference checksum differs from frozen plan")
        reference = parse_reference(clip.job, raw)
        db.execute(
            sqlite_insert(ReferenceRecord)
            .values(
                sha256=file.sha256,
                reference_json=reference.model_dump_json(),
            )
            .on_conflict_do_nothing()
        )
        _events(db, "reference", file.sha256, reference)
        for index, mask in enumerate(reference.unscored):
            db.execute(
                sqlite_insert(MaskRecord)
                .values(
                    reference_sha256=file.sha256,
                    event_index=index,
                    start_s=mask.start,
                    end_s=mask.end,
                    reason=mask.reason,
                )
                .on_conflict_do_nothing()
            )
        metrics, details = _rescore(reference, result.prediction, clip)
        if saved:
            previous = saved.metrics.get(file.id)
            if (
                previous is None
                or previous.keys() != metrics.keys()
                or any(
                    not math.isclose(
                        value, previous[name], rel_tol=1e-10, abs_tol=1e-10
                    )
                    for name, value in metrics.items()
                )
            ):
                raise ValueError("offline re-score differs from saved grade")
        attempt_id = path.rsplit("/", 1)[-1]
        db.execute(
            sa.insert(EvaluationRecord).values(
                attempt_id=attempt_id,
                reference_id=file.id,
                reference_sha256=file.sha256,
                scorer_hash=scorer_hash,
                details_json=details,
            )
        )
        for name, value in metrics.items():
            db.execute(
                sa.insert(ScoreRecord).values(
                    attempt_id=attempt_id,
                    reference_id=file.id,
                    scorer_hash=scorer_hash,
                    name=name,
                    value=value,
                )
            )


def _calls(
    root: Path,
    files: dict[str, EvidenceFile],
    path: str,
    metadata: AttemptMetadata,
    events: tuple[TraceEvent, ...],
) -> tuple[ArchivedCall, ...]:
    requested = {
        event.call_id
        for event in events
        if event.kind == TraceEventKind.MODEL_REQUEST and event.call_id is not None
    }
    responses = {
        event.call_id: event
        for event in events
        if event.kind == TraceEventKind.MODEL_RESPONSE
    }
    intents = {}
    receipts = {}
    turns = {}
    charges: dict[str, VerifiedCharge] = {}
    for name in files:
        if not name.startswith(f"{path}/requests/") or not name.endswith(
            "/intent.json"
        ):
            continue
        intent = RequestIntent.model_validate_json(_read(root, files, name))
        directory = name.rsplit("/", 1)[0]
        if (
            intent.attempt_id != metadata.attempt_id
            or intent.trial_id != metadata.trial_id
            or directory.rsplit("/", 1)[-1] != intent.call_id
        ):
            raise ValueError("request intent identity differs from archived attempt")
        intents[intent.call_id] = intent
        receipt_path = f"{directory}/receipt.json"
        receipt = (
            ProviderReceipt.model_validate_json(_read(root, files, receipt_path))
            if receipt_path in files
            else None
        )
        receipts[intent.call_id] = receipt
        charge_path = f"{directory}/verified-charge.json"
        if charge_path in files:
            charge = parse_verified_charge(_read(root, files, charge_path))
            if charge.intent_sha256 != digest(_read(root, files, name)):
                raise ValueError("verified charge differs from request intent")
            charges[intent.call_id] = charge
        turn_path = f"{directory}/turn.json"
        if turn_path in files:
            saved = SavedTranscriptionTurn.model_validate_json(
                _read(root, files, turn_path)
            )
            if saved.intent_sha256 != digest(intent.model_dump_json().encode()):
                raise ValueError("saved turn differs from request intent")
            turns[intent.call_id] = saved.turn
        elif f"{directory}/response.bin" in files and (
            receipt is None or receipt.http_status == 200
        ):
            turns[intent.call_id] = parse_saved_response(
                _read(root, files, f"{directory}/response.bin"),
                direct=intent.direct,
                generation_id=receipt.generation_id if receipt else None,
            )
    calls = []
    for call_id in sorted(requested | intents.keys()):
        turn = turns.get(call_id)
        event = responses.get(call_id)
        if turn is not None and event is not None and event.usage is not None:
            if turn.usage != event.usage:
                raise ValueError("saved turn and trace disagree on request usage")
        usage = turn.usage if turn else event.usage if event else None
        charge = charges.get(call_id)
        if charge is not None:
            if usage is not None and usage.cost_usd is not None:
                if Decimal(str(usage.cost_usd)) != charge.amount_usd:
                    raise ValueError(
                        "verified charge differs from saved provider usage"
                    )
            else:
                usage = (usage or ModelUsage()).model_copy(
                    update={"cost_usd": float(charge.amount_usd)}
                )
        calls.append(
            ArchivedCall(
                call_id,
                intents.get(call_id),
                receipts.get(call_id),
                turn,
                usage,
                charge,
            )
        )
    return tuple(calls)


def _program(
    db: Connection,
    root: Path,
    files: dict[str, EvidenceFile],
    path: str,
    metadata: AttemptMetadata,
    result: TranscriptionResult | None,
    expected_audio_sha256: str | None,
) -> None:
    program_path = f"{path}/program/program.json"
    if program_path not in files:
        return
    program = TranscriptionProgram.model_validate_json(_read(root, files, program_path))
    if (
        program.job != metadata.job
        or program.trial_id != metadata.trial_id
        or program.route.model != metadata.model
    ):
        raise ValueError("program differs from archived attempt identity")
    if program.result is not None and result is not None and program.result != result:
        raise ValueError("program final result differs from archived attempt")
    for index, item in enumerate(program.cells, 1):
        if item.path != f"cell-{index:04}.py":
            raise ValueError("program cells are not in execution order")
    for item in (*program.dependencies, *program.cells):
        validate_evidence_path(item.path)
        raw = _read(root, files, f"{path}/program/{item.path}")
        if digest(raw) != item.sha256:
            raise ValueError("program dependency differs from saved program")
    if expected_audio_sha256 is not None and not any(
        item.path == "clip.wav" and item.sha256 == expected_audio_sha256
        for item in program.dependencies
    ):
        raise ValueError("program audio differs from the frozen clip")
    db.execute(
        sa.insert(ProgramRecord).values(
            attempt_id=metadata.attempt_id,
            program_json=program.model_dump_json(),
        )
    )


def _attempt(
    db: Connection,
    root: Path,
    files: dict[str, EvidenceFile],
    archived: ArchivedPlan,
    trial: ExperimentTrial,
    path: str,
) -> None:
    clip = _clip(archived.plan, trial)
    metadata = parse_attempt(_read(root, files, f"{path}/attempt.json"))
    if (
        metadata.trial_id != trial.id
        or metadata.attempt_id != path.rsplit("/", 1)[-1]
        or metadata.job != clip.job
        or metadata.model != trial.model
        or metadata.dataset != clip.dataset
        or metadata.environment != archived.plan.environment
    ):
        raise ValueError("attempt identity differs from frozen trial")
    result_path = f"{path}/result.json"
    result: TranscriptionResult | None = (
        parse_result(clip.job, _read(root, files, result_path))
        if result_path in files
        else None
    )
    raw_events = _read(root, files, f"{path}/events.jsonl")
    events = parse_trace_events(
        raw_events[: raw_events.rfind(b"\n") + 1].decode(),
        completed=isinstance(result, CompletedResult),
    )
    calls = _calls(root, files, path, metadata, events)
    route = next(route for route in archived.plan.routes if route.model == trial.model)
    for call in calls:
        if call.intent is not None and (
            call.intent.model != route.model
            or call.intent.provider != route.provider
            or call.intent.max_output_tokens > route.max_output_tokens
        ):
            raise ValueError("request route differs from frozen plan")
    known_cost = sum(
        (
            Decimal(str(call.usage.cost_usd))
            for call in calls
            if call.usage and call.usage.cost_usd is not None
        ),
        Decimal(0),
    )
    cost = (
        None
        if any(call.usage is None or call.usage.cost_usd is None for call in calls)
        else float(known_cost)
    )
    if archived.plan.execution == ExecutionKind.LOCAL_BASELINE:
        if known_cost:
            raise ValueError("local baseline reported a provider charge")
        cost = 0.0
    reconciliation = f"{archived.prefix}/reconciliations/{metadata.attempt_id}.json"
    reconciled = reconciliation in files
    if reconciled:
        settled = Decimal(_read(root, files, reconciliation).decode())
        if cost is not None or not settled.is_finite() or settled < known_cost:
            raise ValueError("invalid attempt cost reconciliation")
        cost = float(settled)
    resources_path = f"{path}/resources.json"
    resources = (
        InferenceResources.model_validate_json(_read(root, files, resources_path))
        if resources_path in files
        else None
    )
    latency = (
        max(0.0, (events[-1].at - metadata.started_at).total_seconds())
        if events
        else 0.0
    )
    db.execute(
        sa.insert(AttemptRecord).values(
            attempt_id=metadata.attempt_id,
            trial_id=trial.id,
            status=result.status if result is not None else TrialStatus.INTERRUPTED,
            started_at=metadata.started_at.isoformat(),
            latency_s=resources.elapsed_s if resources else latency,
            run_cost_usd=cost,
            original_cost_usd=cost if archived.kind == EvidenceKind.FRESH else None,
            reported_cost_usd=float(known_cost),
            model_requests=len(calls),
            response_hash=digest(result.model_dump_json().encode()) if result else None,
            archive=path,
            metadata_json=metadata.model_dump_json(),
            result_json=result.model_dump_json() if result else None,
            resources_json=resources.model_dump_json() if resources else None,
            cost_reconciled=reconciled,
        )
    )
    prompt = next(item for item in clip.prompts if item.condition == trial.condition)
    _program(
        db,
        root,
        files,
        path,
        metadata,
        result,
        None if prompt.mute_audio else clip.wav_sha256,
    )
    for call in calls:
        db.execute(
            sa.insert(CallRecord).values(
                attempt_id=metadata.attempt_id,
                call_id=call.id,
                intent_json=call.intent.model_dump_json() if call.intent else None,
                receipt_json=call.receipt.model_dump_json() if call.receipt else None,
                usage_json=call.usage.model_dump_json() if call.usage else None,
                response_json=call.turn.model_dump_json() if call.turn else None,
                cost_usd=call.usage.cost_usd if call.usage else None,
                verified_charge_json=call.verified_charge.model_dump_json()
                if call.verified_charge
                else None,
            )
        )
    if isinstance(result, CompletedResult):
        _events(db, "prediction", metadata.attempt_id, result.prediction)
        _score_attempt(db, root, files, path, clip, result)


def _index_experiment(
    db: Connection,
    root: Path,
    files: dict[str, EvidenceFile],
    archived: ArchivedPlan,
) -> None:
    plan = archived.plan
    db.execute(
        sa.insert(ExperimentRecord).values(
            experiment_id=plan.experiment_id,
            source_kind=archived.kind,
            execution=plan.execution,
            protocol=plan.protocol,
            stage=plan.stage,
            revision=plan.code_revision,
            code_hash=plan.code_sha256,
            plan_hash=digest(plan.model_dump_json().encode()),
            archive_prefix=archived.prefix,
            plan_json=plan.model_dump_json(),
        )
    )
    trials = {trial.id: trial for trial in trial_ledger(plan)}
    for trial in trials.values():
        _validate_manifest(root, files, _clip(plan, trial))
        _insert_trial(db, archived, trial)
    initialized = set()
    for name in sorted(files):
        if name.startswith(f"{archived.prefix}/attempts/") and name.endswith(
            "/attempt.json"
        ):
            path = name.rsplit("/", 1)[0]
            relative = path.removeprefix(f"{archived.prefix}/attempts/").split("/")
            if len(relative) != 2 or relative[0] not in trials:
                raise ValueError("attempt is not in the frozen trial ledger")
            _attempt(db, root, files, archived, trials[relative[0]], path)
            initialized.add(path)
    for name in files:
        attempt_prefix = f"{archived.prefix}/attempts/"
        if name.startswith(attempt_prefix) and (
            name.endswith("/result.json") or name.endswith("/intent.json")
        ):
            parts = name.removeprefix(attempt_prefix).split("/")
            if (
                len(parts) < 3
                or attempt_prefix + "/".join(parts[:2]) not in initialized
            ):
                raise ValueError(
                    "dispatched attempt is missing initialization evidence"
                )
    duplicated = db.execute(
        sa.select(AttemptRecord.trial_id)
        .where(AttemptRecord.status == "complete")
        .group_by(AttemptRecord.trial_id)
        .having(sa.func.count() > 1)
    ).fetchone()
    if duplicated:
        raise ValueError("multiple completed predictions for one scheduled trial")
    for name in files:
        prefix = f"{archived.prefix}/baselines/receipts/"
        if not name.startswith(prefix) or not name.endswith(".json"):
            continue
        pieces = name.removeprefix(prefix).split("/")
        if len(pieces) != 2 or pieces[0] not in trials:
            raise ValueError("baseline receipt is not in the frozen trial ledger")
        trial = trials[pieces[0]]
        clip = _clip(plan, trial)
        receipt = BaselineReceipt.model_validate_json(_read(root, files, name))
        if receipt.prediction is not None:
            validate_prediction(clip.job, receipt.prediction)
        prompt = next(
            item for item in clip.prompts if item.condition == trial.condition
        )
        if receipt.model != trial.model or (
            not prompt.mute_audio and receipt.audio_sha256 != clip.wav_sha256
        ):
            raise ValueError("baseline receipt differs from frozen trial")
        native_path = None
        if receipt.native_output is not None:
            matching = sorted(
                item.path
                for item in files.values()
                if item.path.startswith(archived.prefix + "/")
                and item.sha256 == receipt.native_output.sha256
            )
            if not matching:
                raise ValueError("native baseline output is missing or mismatched")
            native_path = matching[0]
        db.execute(
            sa.insert(BaselineReceiptRecord).values(
                path=name,
                trial_id=trial.id,
                receipt_json=receipt.model_dump_json(),
                native_sha256=receipt.native_output.sha256
                if receipt.native_output
                else None,
                native_archive_path=native_path,
            )
        )


def _index_queues(db: Connection, root: Path, files: dict[str, EvidenceFile]) -> None:
    for name in files:
        if not name.startswith("queues/") or not name.endswith("/queue.json"):
            continue
        prefix = name.rsplit("/", 1)[0]
        snapshot = QueueSnapshot.model_validate_json(_read(root, files, name))
        policy_path = f"{prefix}/spending-policy.json"
        state_path = f"{prefix}/spending-state.json"
        report_path = f"{prefix}/spending-report.json"
        policy = (
            parse_spending_policy(_read(root, files, policy_path))
            if policy_path in files
            else None
        )
        state = (
            parse_spending_state(_read(root, files, state_path))
            if state_path in files
            else None
        )
        report = (
            SpendingReport.model_validate_json(_read(root, files, report_path))
            if report_path in files
            else None
        )
        identity = digest(snapshot.model_dump_json().encode())
        if policy is not None and {
            entry.experiment_id for entry in policy.experiments
        } != {plan.experiment_id for plan in snapshot.plans}:
            raise ValueError("spending policy differs from archived queue")
        if state is not None:
            if (
                policy is None
                or state.queue_sha256 != identity
                or state.policy_sha256 != digest(policy.model_dump_json().encode())
            ):
                raise ValueError("spending state differs from archived queue/policy")
            for entry in state.reservations:
                validate_evidence_path(entry.attempt)
                if entry.receipt_file is not None:
                    validate_evidence_path(entry.receipt_file)
                    if (
                        digest(_read(root, files, f"{prefix}/{entry.receipt_file}"))
                        != entry.receipt_sha256
                    ):
                        raise ValueError("settled queue receipt is missing or changed")
                    if entry.kind == ExpenseKind.SANDBOX:
                        receipt = parse_verified_charge(
                            _read(root, files, f"{prefix}/{entry.receipt_file}")
                        )
                        if (
                            receipt.reservation_id != entry.id
                            or receipt.amount_usd != entry.amount_usd
                        ):
                            raise ValueError(
                                "settled sandbox amount differs from receipt"
                            )
                if entry.intent_sha256 is not None:
                    intent = (
                        f"{prefix}/{entry.attempt}/requests/{entry.call_id}/intent.json"
                    )
                    if digest(_read(root, files, intent)) != entry.intent_sha256:
                        raise ValueError("queue spending intent is missing or changed")
                if entry.call_id is not None and entry.amount_usd is not None:
                    attempt = entry.attempt.rsplit("/", 1)[-1]
                    call = db.execute(
                        sa.select(
                            CallRecord.cost_usd, CallRecord.verified_charge_json
                        ).where(
                            CallRecord.attempt_id == attempt,
                            CallRecord.call_id == entry.call_id,
                        )
                    ).fetchone()
                    if call is not None and call[1] is not None:
                        charge = parse_verified_charge(call[1])
                        if (
                            charge.reservation_id != entry.id
                            or charge.intent_sha256 != entry.intent_sha256
                        ):
                            raise ValueError(
                                "verified charge differs from queue reservation"
                            )
                    if call is not None and (
                        call[0] is None or Decimal(str(call[0])) != entry.amount_usd
                    ):
                        raise ValueError(
                            "settled queue amount differs from call receipt"
                        )
                    if call is None and entry.amount_usd != 0:
                        raise ValueError("settled queue expense has no archived call")
        db.execute(
            sa.insert(QueueRecord).values(
                queue_sha256=identity,
                archive_prefix=prefix,
                queue_json=snapshot.model_dump_json(),
                policy_json=policy.model_dump_json() if policy else None,
                state_json=state.model_dump_json() if state else None,
                report_json=report.model_dump_json() if report else None,
            )
        )


def rebuild_index(root: Path, database: Path) -> RebuildReport:
    if any(
        database.resolve().is_relative_to((root / name).resolve())
        for name in ("objects", "snapshots")
    ):
        raise ValueError("analysis database cannot replace immutable evidence")
    files, experiments, identities = _merged_evidence(root)
    temporary = database.with_name(f".{database.name}.{uuid4().hex}.tmp")
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        engine = database_engine(temporary)
        try:
            with engine.begin() as db:
                db.exec_driver_sql("BEGIN IMMEDIATE")
                upgrade_database(db)
                db.execute(
                    sa.insert(ArchiveMetadataRecord).values(
                        key="schema_version", value=SCHEMA_VERSION
                    )
                )
                for identity, manifest in load_snapshots(root):
                    db.execute(
                        sa.insert(SnapshotRecord).values(
                            snapshot_id=identity,
                            captured_at=manifest.captured_at.isoformat(),
                        )
                    )
                    if manifest.files:
                        db.execute(
                            sa.insert(FileRecord),
                            [
                                dict(
                                    snapshot_id=identity,
                                    path=item.path,
                                    sha256=item.sha256,
                                    size=item.size,
                                )
                                for item in manifest.files
                            ],
                        )
                for archived in experiments:
                    _index_experiment(db, root, files, archived)
                _index_queues(db, root, files)
                counts = [
                    db.execute(
                        sa.select(sa.func.count()).select_from(model)
                    ).scalar_one()
                    for model in (
                        ExperimentRecord,
                        TrialRecord,
                        AttemptRecord,
                        ScoreRecord,
                    )
                ]
                scored = db.execute(
                    sa.select(sa.func.count(sa.distinct(EvaluationRecord.attempt_id)))
                ).scalar_one()
                view = results_view(db, include_mocks=True)
                mocks = db.execute(
                    sa.select(sa.func.count())
                    .select_from(view)
                    .where(view.c.source_kind == "mock")
                ).scalar_one()
                validate_database(db)
                if db.exec_driver_sql("PRAGMA foreign_key_check").first():
                    raise ValueError("analysis index contains broken references")
        finally:
            engine.dispose()
        os.replace(temporary, database)
    finally:
        temporary.unlink(missing_ok=True)
    return RebuildReport(
        snapshots=len(identities),
        experiments=counts[0],
        trials=counts[1],
        attempts=counts[2],
        score_values=counts[3],
        scored_attempts=scored,
        mocks=mocks,
    )


def export_trials(
    database: Path, target: Path, *, include_mocks: bool = False
) -> ExportManifest:
    engine = database_engine(database, read_only=True)
    try:
        with engine.connect() as db:
            validate_database(db)
            version = db.scalar(
                sa.select(ArchiveMetadataRecord.value).where(
                    ArchiveMetadataRecord.key == "schema_version"
                )
            )
            if version != SCHEMA_VERSION:
                raise ValueError("unsupported analysis database schema")
            view = results_view(db, include_mocks=include_mocks)
            cursor = db.execute(
                sa.select(view).order_by(view.c.experiment_id, view.c.sequence)
            )
            rows = cursor.fetchall()
            output = io.StringIO(newline="")
            writer = csv.writer(output, lineterminator="\n")
            writer.writerow(cursor.keys())
            writer.writerows(rows)
            identities = tuple(
                db.scalars(
                    sa.select(SnapshotRecord.snapshot_id).order_by(
                        SnapshotRecord.snapshot_id
                    )
                )
            )
    finally:
        engine.dispose()
    raw = output.getvalue()
    manifest = ExportManifest(
        v=1,
        schema_version=SCHEMA_VERSION,
        snapshot_ids=identities,
        rows=len(rows),
        sha256=digest(raw.encode()),
    )
    replace_private(target, raw)
    replace_private(
        target.with_suffix(target.suffix + ".manifest.json"),
        manifest.model_dump_json(indent=2),
    )
    return manifest


def materialize_program(
    root: Path, attempt_id: str, destination: Path
) -> ProgramRestore:
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("program destination must not exist")
    if destination.resolve().is_relative_to(
        root.resolve()
    ) or root.resolve().is_relative_to(destination.resolve()):
        raise ValueError(
            "program destination must be separate from the evidence archive"
        )
    files, _, _ = _merged_evidence(root)
    matching = [
        name for name in files if name.endswith(f"/{attempt_id}/program/program.json")
    ]
    if len(matching) != 1:
        raise ValueError("attempt must identify one archived program")
    program_raw = _read(root, files, matching[0])
    program = TranscriptionProgram.model_validate_json(program_raw)
    prefix = matching[0].rsplit("/", 1)[0]
    contents = {"program.json": program_raw}
    for index, cell in enumerate(program.cells, 1):
        if cell.path != f"cell-{index:04}.py":
            raise ValueError("program cells are not in execution order")
    for item in (*program.dependencies, *program.cells):
        validate_evidence_path(item.path)
        if item.path in contents:
            raise ValueError("program file names are not unique")
        raw = _read(root, files, f"{prefix}/{item.path}")
        if digest(raw) != item.sha256:
            raise ValueError("program dependency differs from saved program")
        contents[item.path] = raw
    result = ProgramRestore(
        attempt_id=attempt_id, files=len(contents), program_sha256=digest(program_raw)
    )
    destination.mkdir(mode=0o700, parents=True)
    for name, raw in contents.items():
        target = destination / name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        save_bytes(target, raw)
    return result
