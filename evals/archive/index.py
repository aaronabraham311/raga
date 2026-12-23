import csv
import io
import json
import math
import os
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from pydantic import TypeAdapter

from evals.archive.enums import EvidenceKind
from evals.archive.parsers import validate_evidence_path
from evals.archive.schemas import (
    EvidenceFile,
    ExportManifest,
    ProgramRestore,
    RebuildReport,
)
from evals.archive.store import digest, load_snapshots, read_file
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
    RequestIntent,
    SavedTranscriptionTurn,
    TranscriptionProgram,
    TrialGrade,
)
from evals.score import scorer_config
from evals.scorers import chords, melody
from runner.enums import TraceEventKind
from runner.parsers import parse_attempt, parse_result, parse_trace_events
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
SQL = """
PRAGMA foreign_keys=ON;
CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE snapshots(snapshot_id TEXT PRIMARY KEY,captured_at TEXT NOT NULL);
CREATE TABLE files(
 snapshot_id TEXT REFERENCES snapshots,path TEXT,sha256 TEXT,size INTEGER,
 PRIMARY KEY(snapshot_id,path));
CREATE TABLE experiments(
 experiment_id TEXT PRIMARY KEY,source_kind TEXT NOT NULL,execution TEXT,
 protocol TEXT,stage TEXT,revision TEXT,code_hash TEXT,plan_hash TEXT,
 archive_prefix TEXT,plan_json TEXT NOT NULL);
CREATE TABLE trials(
 trial_id TEXT PRIMARY KEY,experiment_id TEXT REFERENCES experiments,
 sequence INTEGER,dataset TEXT,panel TEXT,recording_id TEXT,group_id TEXT,
 case_id TEXT,task TEXT,split TEXT,wav_sha256 TEXT,pcm_sha256 TEXT,
 model TEXT,condition TEXT,repeat INTEGER,duration_s REAL,scorer TEXT,
 ref_hash TEXT,prompt TEXT,mute_audio INTEGER,crop_start_frame INTEGER,
 crop_end_frame INTEGER,scorer_json TEXT,trial_json TEXT);
CREATE TABLE attempts(
 attempt_id TEXT PRIMARY KEY,trial_id TEXT REFERENCES trials,status TEXT,
 started_at TEXT,latency_s REAL,run_cost_usd REAL,original_cost_usd REAL,
 reported_cost_usd REAL,model_requests INTEGER,response_hash TEXT,
 archive TEXT,metadata_json TEXT,result_json TEXT,resources_json TEXT,
 cost_reconciled INTEGER);
CREATE TABLE programs(attempt_id TEXT PRIMARY KEY REFERENCES attempts,program_json TEXT);
CREATE TABLE calls(
 attempt_id TEXT REFERENCES attempts,call_id TEXT,intent_json TEXT,
 receipt_json TEXT,usage_json TEXT,response_json TEXT,cost_usd REAL,
 PRIMARY KEY(attempt_id,call_id));
CREATE TABLE scores(
 attempt_id TEXT REFERENCES attempts,reference_id TEXT,scorer_hash TEXT,
 name TEXT,value REAL,PRIMARY KEY(attempt_id,reference_id,scorer_hash,name));
CREATE TABLE evaluations(
 attempt_id TEXT REFERENCES attempts,reference_id TEXT,reference_sha256 TEXT,
 scorer_hash TEXT,details_json TEXT,
 PRIMARY KEY(attempt_id,reference_id,scorer_hash));
CREATE TABLE reference_records(sha256 TEXT PRIMARY KEY,reference_json TEXT);
CREATE TABLE events(
 owner TEXT,owner_id TEXT,event_index INTEGER,start_s REAL,end_s REAL,
 pitch REAL,chord TEXT,data_json TEXT,
 PRIMARY KEY(owner,owner_id,event_index));
CREATE TABLE masks(
 reference_sha256 TEXT REFERENCES reference_records,event_index INTEGER,
 start_s REAL,end_s REAL,reason TEXT,PRIMARY KEY(reference_sha256,event_index));
CREATE VIEW trial_results AS
 SELECT e.source_kind,t.*,a.attempt_id,a.status,a.latency_s,
 CASE WHEN EXISTS(SELECT 1 FROM attempts c WHERE c.trial_id=t.trial_id
                  AND c.run_cost_usd IS NULL) THEN NULL
      ELSE COALESCE((SELECT SUM(c.run_cost_usd) FROM attempts c
                     WHERE c.trial_id=t.trial_id),0) END AS run_cost_usd,
 (SELECT COUNT(*) FROM attempts c WHERE c.trial_id=t.trial_id) AS attempt_count,
 MAX(0,(SELECT COUNT(*) FROM attempts c WHERE c.trial_id=t.trial_id)-1) AS retry_count,
 (SELECT SUM(c.model_requests) FROM attempts c
   WHERE c.trial_id=t.trial_id) AS model_requests,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='major_minor_accuracy') AS harmony,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='boundary_250ms_f1') AS f1_250,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='boundary_100ms_f1') AS f1_100,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='note_f1') AS note_f1,
 (SELECT MAX(s.value) FROM scores s WHERE s.attempt_id=a.attempt_id
   AND s.name='note_with_offset_f1') AS note_with_offset_f1
 FROM experiments e JOIN trials t USING(experiment_id)
 LEFT JOIN attempts a ON a.attempt_id=(SELECT b.attempt_id FROM attempts b
   WHERE b.trial_id=t.trial_id
   ORDER BY (b.status='complete') DESC,b.started_at DESC,b.attempt_id DESC LIMIT 1);
CREATE VIEW results AS SELECT * FROM trial_results WHERE source_kind!='mock';
CREATE VIEW matched_guitar AS
 SELECT a.recording_id,a.group_id,a.harmony AS carbon_replay_harmony,
 b.harmony AS chordformer_harmony,
 100*(a.harmony-b.harmony) AS harmony_delta_pp,
 100*(a.f1_250-b.f1_250) AS timing_delta_pp
 FROM results a JOIN results b
 USING(panel,recording_id,wav_sha256,pcm_sha256,ref_hash,scorer,repeat,condition)
 WHERE a.model='raga-carbon-signal-replay' AND b.model='chordformer'
 AND a.panel='GuitarSet-accompaniment';
"""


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
                if item.path.endswith(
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
                    )
                ) or ("/program/" in item.path and item.path.endswith((".py", ".wav"))):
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
    db: sqlite3.Connection, archived: ArchivedPlan, trial: ExperimentTrial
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
        "INSERT INTO trials VALUES(" + ",".join("?" for _ in range(24)) + ")",
        (
            trial.id,
            trial.experiment_id,
            trial.sequence,
            trial.dataset,
            panel,
            trial.recording_id,
            clip.case.group_id,
            trial.case_id,
            clip.job.task,
            clip.case.split,
            clip.wav_sha256,
            clip.case.prepared_pcm_sha256,
            trial.model,
            trial.condition,
            trial.repeat,
            clip.job.duration_s,
            digest(config_json.encode()),
            reference_identity,
            prompt.text,
            prompt.mute_audio,
            clip.case.crop.start_frame,
            clip.case.crop.end_frame,
            config_json,
            trial.model_dump_json(),
        ),
    )


def _events(
    db: sqlite3.Connection,
    owner: str,
    identity: str,
    prediction: Prediction | ChordReference | MelodyReference | NotesReference,
) -> None:
    for index, event in enumerate(prediction.events):
        db.execute(
            "INSERT OR IGNORE INTO events VALUES(?,?,?,?,?,?,?,?)",
            (
                owner,
                identity,
                index,
                event.start,
                event.end,
                getattr(event, "midi", None),
                getattr(event, "chord", None),
                event.model_dump_json(),
            ),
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
    db: sqlite3.Connection,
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
            "INSERT OR IGNORE INTO reference_records VALUES(?,?)",
            (file.sha256, reference.model_dump_json()),
        )
        _events(db, "reference", file.sha256, reference)
        for index, mask in enumerate(reference.unscored):
            db.execute(
                "INSERT OR IGNORE INTO masks VALUES(?,?,?,?,?)",
                (file.sha256, index, mask.start, mask.end, mask.reason),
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
            "INSERT INTO evaluations VALUES(?,?,?,?,?)",
            (attempt_id, file.id, file.sha256, scorer_hash, details),
        )
        for name, value in metrics.items():
            db.execute(
                "INSERT INTO scores VALUES(?,?,?,?,?)",
                (attempt_id, file.id, scorer_hash, name, value),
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
        calls.append(
            ArchivedCall(
                call_id,
                intents.get(call_id),
                receipts.get(call_id),
                turn,
                usage,
            )
        )
    return tuple(calls)


def _program(
    db: sqlite3.Connection,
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
        "INSERT INTO programs VALUES(?,?)",
        (metadata.attempt_id, program.model_dump_json()),
    )


def _attempt(
    db: sqlite3.Connection,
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
        "INSERT INTO attempts VALUES(" + ",".join("?" for _ in range(15)) + ")",
        (
            metadata.attempt_id,
            trial.id,
            result.status if result is not None else TrialStatus.INTERRUPTED,
            metadata.started_at.isoformat(),
            resources.elapsed_s if resources else latency,
            cost,
            cost if archived.kind == EvidenceKind.FRESH else None,
            float(known_cost),
            len(calls),
            digest(result.model_dump_json().encode()) if result else None,
            path,
            metadata.model_dump_json(),
            result.model_dump_json() if result else None,
            resources.model_dump_json() if resources else None,
            reconciled,
        ),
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
            "INSERT INTO calls VALUES(?,?,?,?,?,?,?)",
            (
                metadata.attempt_id,
                call.id,
                call.intent.model_dump_json() if call.intent else None,
                call.receipt.model_dump_json() if call.receipt else None,
                call.usage.model_dump_json() if call.usage else None,
                call.turn.model_dump_json() if call.turn else None,
                call.usage.cost_usd if call.usage else None,
            ),
        )
    if isinstance(result, CompletedResult):
        _events(db, "prediction", metadata.attempt_id, result.prediction)
        _score_attempt(db, root, files, path, clip, result)


def _index_experiment(
    db: sqlite3.Connection,
    root: Path,
    files: dict[str, EvidenceFile],
    archived: ArchivedPlan,
) -> None:
    plan = archived.plan
    db.execute(
        "INSERT INTO experiments VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            plan.experiment_id,
            archived.kind,
            plan.execution,
            plan.protocol,
            plan.stage,
            plan.code_revision,
            plan.code_sha256,
            digest(plan.model_dump_json().encode()),
            archived.prefix,
            plan.model_dump_json(),
        ),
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
        "SELECT trial_id FROM attempts WHERE status='complete' "
        "GROUP BY trial_id HAVING COUNT(*)>1"
    ).fetchone()
    if duplicated:
        raise ValueError("multiple completed predictions for one scheduled trial")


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
        with sqlite3.connect(temporary) as db:
            db.executescript(SQL)
            db.execute(
                "INSERT INTO metadata VALUES('schema_version',?)", (SCHEMA_VERSION,)
            )
            for identity, manifest in load_snapshots(root):
                db.execute(
                    "INSERT INTO snapshots VALUES(?,?)",
                    (identity, manifest.captured_at.isoformat()),
                )
                db.executemany(
                    "INSERT INTO files VALUES(?,?,?,?)",
                    (
                        (identity, item.path, item.sha256, item.size)
                        for item in manifest.files
                    ),
                )
            for archived in experiments:
                _index_experiment(db, root, files, archived)
            counts = [
                db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("experiments", "trials", "attempts", "scores")
            ]
            scored = db.execute(
                "SELECT COUNT(DISTINCT attempt_id) FROM evaluations"
            ).fetchone()[0]
            mocks = db.execute(
                "SELECT COUNT(*) FROM trial_results WHERE source_kind='mock'"
            ).fetchone()[0]
            db.commit()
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
    with sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True) as db:
        version = db.execute(
            "SELECT value FROM metadata WHERE key='schema_version'"
        ).fetchone()
        if version != (SCHEMA_VERSION,):
            raise ValueError("unsupported analysis database schema")
        view = "trial_results" if include_mocks else "results"
        cursor = db.execute(f"SELECT * FROM {view} ORDER BY experiment_id,sequence")
        rows = cursor.fetchall()
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(column[0] for column in cursor.description)
        writer.writerows(rows)
        identities = tuple(
            row[0]
            for row in db.execute(
                "SELECT snapshot_id FROM snapshots ORDER BY snapshot_id"
            )
        )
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
