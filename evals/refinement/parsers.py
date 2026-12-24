from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter

from evals.enums import DatasetSplit
from evals.experiment_plan import sha256
from evals.manifest import prepare_job, read_reference
from evals.parsers import parse_manifest
from evals.refinement.enums import Arm, Decision
from evals.refinement.schemas import Packet, Pair, Plan, Review
from evals.schemas import (
    ChordReference,
    ModelRoute,
    NotesReference,
    TranscriptionProgram,
)
from runner.enums import AgentTool
from runner.parsers import parse_prediction
from runner.schemas import (
    ChordPrediction,
    CompletedResult,
    NotesPrediction,
    TranscriptionJob,
)
from runner.tracing import redact


@dataclass(frozen=True)
class Clip:
    pair: Pair
    job: TranscriptionJob
    audio: bytes
    packet: Packet
    reference: ChordReference | NotesReference
    reference_sha256: str
    route: ModelRoute


def load_clips(path: Path, datasets: list[Path]) -> list[Clip]:
    pairs = TypeAdapter(list[Pair]).validate_json(path.read_bytes())
    if (
        not pairs
        or len({p.id for p in pairs}) != len(pairs)
        or len({p.wav_sha256 for p in pairs}) != len(pairs)
    ):
        raise ValueError("expected unique development recordings")
    cases = [
        (root, c)
        for root in datasets
        for c in parse_manifest((root / "manifest.json").read_bytes()).cases
    ]
    clips = []
    for p in pairs:
        ((root, case),) = [item for item in cases if item[1].id == p.id]
        if (
            case.split != DatasetSplit.DEVELOPMENT
            or p.task != case.task
            or set(p.review_order) != set(Arm)
        ):
            raise ValueError("expected a development case and one review per arm")
        job, wav = prepare_job(root, case)
        draft_file = path.parent / p.draft
        raw = draft_file.read_bytes()
        if (
            sha256(wav) != p.wav_sha256
            or (path.parent / p.audio).read_bytes() != wav
            or sha256(raw) != p.draft_sha256
        ):
            raise ValueError("audio or draft differs from frozen pair")
        draft = parse_prediction(job, raw)
        program = TranscriptionProgram.model_validate_json(
            (draft_file.parent / "program/program.json").read_bytes()
        )
        if (
            not isinstance(draft, (NotesPrediction, ChordPrediction))
            or program.job != job
            or not isinstance(program.result, CompletedResult)
            or program.result.id != job.id
            or program.result.prediction != draft
            or not any(
                f.path == "clip.wav" and f.sha256 == p.wav_sha256
                for f in program.dependencies
            )
        ):
            raise ValueError("program does not match accepted draft")
        outputs = tuple(
            redact(o.output)
            .replace(job.id, "[id]")
            .replace(case.recording_id, "[recording]")
            if not case.recording_id.isdecimal()
            else redact(o.output).replace(job.id, "[id]")
            for o in program.observations
            if o.action.name == AgentTool.RUN_PYTHON
            and o.exit_code == 0
            and o.output.strip()
        )
        (ref,) = case.references
        reference = read_reference(root, ref, job)
        if not isinstance(reference, (ChordReference, NotesReference)):
            raise ValueError("expected chord or note reference")
        clips.append(
            Clip(
                p,
                job,
                wav,
                Packet(duration_s=job.duration_s, draft=draft, observations=outputs),
                reference,
                ref.sha256,
                program.route,
            )
        )
    return clips


def parse_plan(text: str, duration: float) -> Plan:
    plan = Plan.model_validate_json(text)
    if not 0 < plan.end - plan.start <= 2 or plan.end > duration:
        raise ValueError(
            "measurement must lie within the clip and last at most two seconds"
        )
    return plan


def parse_review(clip: Clip, plan: Plan, text: str) -> Review:
    draft = clip.packet.draft
    if text.strip() == Decision.KEEP:
        return Review(decision=Decision.KEEP, prediction=draft)
    try:
        prediction = parse_prediction(clip.job, text)
        if not isinstance(prediction, (NotesPrediction, ChordPrediction)):
            raise ValueError("wrong task")
        if outside(draft, plan) != outside(prediction, plan):
            raise ValueError("changed events outside selected passage")
    except ValueError:
        return Review(
            decision=Decision.INVALID,
            prediction=draft,
            error="invalid prediction or edit outside selected passage",
        )
    return Review(decision=Decision.REPLACE, prediction=prediction)


def outside(prediction: NotesPrediction | ChordPrediction, plan: Plan) -> Counter:
    return Counter(
        e for e in prediction.events if e.end <= plan.start or e.start >= plan.end
    )
