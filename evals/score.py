import argparse
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from evals.manifest import _dataset_file, prepare_job, read_reference
from evals.parsers import parse_manifest
from evals.schemas import ChordReference
from evals.scorers.chords import BOUNDARY_TOLERANCES_MS, SCORER_VERSION, score_chords
from runner.schemas import ChordPrediction, CompletedResult
from runner.tracing import read_attempt, save_grade, write_private_file


def score_attempt(dataset_root: Path, attempt_path: Path) -> dict:
    metadata, _, result = read_attempt(attempt_path)
    if not isinstance(result, CompletedResult):
        raise ValueError("attempt has no completed prediction to score")
    manifest = parse_manifest(_dataset_file(dataset_root, "manifest.json").read_bytes())
    cases = [case for case in manifest.cases if case.id == metadata.job.id]
    if len(cases) != 1:
        raise ValueError("attempt must match exactly one manifest case")
    case = cases[0]
    job, _ = prepare_job(dataset_root, case)
    if job != metadata.job:
        raise ValueError("attempt job differs from manifest case")
    if not isinstance(result.prediction, ChordPrediction):
        raise ValueError("scorer requires a chord prediction")
    # AAM lacks performed extensions and bass; richer metrics are meaningful on GuitarSet.
    rich_harmony = manifest.dataset.lower() == "guitarset"
    config = {
        "scorer": "chords",
        "version": SCORER_VERSION,
        "boundary_tolerances_ms": list(BOUNDARY_TOLERANCES_MS),
        "boundary_projection": "root_and_triad",
        "inversion_policy": "ignore_except_explicit_bass",
        "no_chord_policy": "explicit_N",
        "excluded_policy": "mask_and_unknown_gaps",
        "rich_harmony": rich_harmony,
        "empty_event_f1": "undefined",
        "mir_eval_version": "0.8.2",
    }
    references = []
    for reference_file in case.references:
        reference = read_reference(dataset_root, reference_file, job)
        if not isinstance(reference, ChordReference):
            raise ValueError("scorer requires a chord reference")
        score = score_chords(
            reference, result.prediction, job.duration_s, rich_harmony=rich_harmony
        )
        identity = {
            "config": config,
            "reference_id": reference_file.id,
            "reference_sha256": reference_file.sha256,
        }
        digest = hashlib.sha256(
            json.dumps(identity, sort_keys=True).encode()
        ).hexdigest()
        grade = save_grade(
            attempt_path,
            scorer="chords",
            scorer_version=f"{SCORER_VERSION}-{digest}",
            metrics=score.metrics,
        )
        references.append(
            {
                **identity,
                "grade": grade.model_dump(mode="json"),
                "errors": [asdict(error) for error in score.errors],
            }
        )
    report = {
        "v": 1,
        "dataset": manifest.dataset,
        "release": manifest.release,
        "manifest_version": manifest.manifest_version,
        "case_id": case.id,
        "split": case.split.value,
        "attempt_id": metadata.attempt_id,
        "duration_s": job.duration_s,
        "references": references,
    }
    report_digest = hashlib.sha256(
        json.dumps(report, sort_keys=True).encode()
    ).hexdigest()
    directory = attempt_path / "evaluations"
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / f"chords-{SCORER_VERSION}-{report_digest}.json"
    content = json.dumps(report, indent=2, sort_keys=True) + "\n"
    try:
        write_private_file(target, content)
    except FileExistsError:
        if target.read_text() != content:
            raise ValueError(
                "evaluation already exists with different contents"
            ) from None
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Score an archived transcription against its private references."
    )
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("attempt_path", type=Path)
    args = parser.parse_args()
    print(json.dumps(score_attempt(args.dataset_root, args.attempt_path), indent=2))


if __name__ == "__main__":
    main()
