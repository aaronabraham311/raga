import argparse
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from evals.manifest import _dataset_file, prepare_job, read_reference
from evals.parsers import parse_manifest
from evals.schemas import ChordReference, MelodyReference
from evals.scorers import chords, melody
from runner.schemas import ChordPrediction, CompletedResult, MelodyPrediction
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
    prediction = result.prediction
    if isinstance(prediction, ChordPrediction):
        # AAM lacks performed extensions and bass; richer metrics are meaningful on GuitarSet.
        rich_harmony = manifest.dataset.lower() == "guitarset"
        config = {
            "scorer": "chords",
            "version": chords.SCORER_VERSION,
            "boundary_tolerances_ms": list(chords.BOUNDARY_TOLERANCES_MS),
            "boundary_projection": "root_and_triad",
            "inversion_policy": "ignore_except_explicit_bass",
            "no_chord_policy": "explicit_N",
            "excluded_policy": "mask_and_unknown_gaps",
            "rich_harmony": rich_harmony,
            "empty_event_f1": "undefined",
            "mir_eval_version": "0.8.2",
        }
    else:
        config = {
            "scorer": "melody",
            "version": melody.SCORER_VERSION,
            "onset_tolerance_ms": 1000 * melody.ONSET_TOLERANCE_S,
            "relaxed_onset_tolerance_ms": 1000 * melody.RELAXED_ONSET_TOLERANCE_S,
            "pitch_tolerance_cents": 100 * melody.PITCH_TOLERANCE_SEMITONES,
            "offset_ratio": melody.OFFSET_RATIO,
            "offset_min_tolerance_ms": 1000 * melody.OFFSET_MIN_TOLERANCE_S,
            "excluded_policy": "mask_onsets_and_clip_offsets_by_scored_region",
            "rest_policy": "inter_event_gaps_are_rests",
            "empty_event_f1": "undefined",
            "annotator_selection": "max_offset_aware_f1_whole_reference",
            "mir_eval_version": "0.8.2",
        }
    scorer = str(config["scorer"])
    version = str(config["version"])
    references = []
    melody_references = []
    reference_metrics: list[tuple[str, dict[str, float]]] = []
    for reference_file in case.references:
        reference = read_reference(dataset_root, reference_file, job)
        if isinstance(reference, ChordReference) and isinstance(
            prediction, ChordPrediction
        ):
            chord_score = chords.score_chords(
                reference, prediction, job.duration_s, rich_harmony=rich_harmony
            )
            metrics = chord_score.metrics
            errors = [asdict(error) for error in chord_score.errors]
        elif isinstance(reference, MelodyReference) and isinstance(
            prediction, MelodyPrediction
        ):
            melody_references.append((reference_file.id, reference))
            melody_score = melody.score_melody(
                reference, prediction.events, job.duration_s
            )
            metrics = melody_score.metrics
            errors = {
                "missed_notes": [
                    note.model_dump(mode="json") for note in melody_score.missed_notes
                ],
                "extra_notes": [
                    note.model_dump(mode="json") for note in melody_score.extra_notes
                ],
            }
        else:
            raise ValueError("prediction and reference tasks differ")
        reference_metrics.append((reference_file.id, metrics))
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
            scorer=scorer,
            scorer_version=f"{version}-{digest}",
            metrics=metrics,
        )
        references.append(
            {
                **identity,
                "grade": grade.model_dump(mode="json"),
                "errors": errors,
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
        "prepared_pcm_sha256": case.prepared_pcm_sha256,
        "references": references,
    }
    if isinstance(prediction, MelodyPrediction):
        eligible = [
            (ref_id, metrics)
            for ref_id, metrics in reference_metrics
            if "note_with_offset_f1" in metrics
        ]
        if eligible:
            best_id, best_metrics = max(
                eligible, key=lambda item: item[1]["note_with_offset_f1"]
            )
            report["best_reference_id"] = best_id
            report["best_reference_metrics"] = best_metrics
        if len(melody_references) == 2:
            (first_id, first), (second_id, second) = melody_references
            # Match the vocadito paper: evaluate A1 against A2. The offset
            # tolerance is calculated from the selected reference's duration.
            agreement = melody.score_melody(
                second, first.events, job.duration_s, prediction_masks=first.unscored
            )
            report["annotator_agreement"] = {
                "reference_id": second_id,
                "prediction_id": first_id,
                "metrics": agreement.metrics,
            }
    report_digest = hashlib.sha256(
        json.dumps(report, sort_keys=True).encode()
    ).hexdigest()
    directory = attempt_path / "evaluations"
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / f"{scorer}-{version}-{report_digest}.json"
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
