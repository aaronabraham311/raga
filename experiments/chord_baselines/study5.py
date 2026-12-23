import argparse
import csv
import json
from pathlib import Path

from evals.baselines.enums import BaselineKind
from evals.baselines.schemas import (
    ArchivedPrediction,
    BaselineConfig,
    BaselineSet,
    PredictionArchive,
)
from evals.experiment_plan import frozen_file, sha256
from evals.manifest import prepare_job
from evals.parsers import parse_manifest
from experiments.chord_baselines.schemas import (
    ReplayExpectation,
    Study5Case,
    Study5Import,
)
from runner.enums import TranscriptionTask
from runner.parsers import parse_prediction
from runner.schemas import ChordPrediction
from runner.tracing import write_private_file


def import_study5(repo: Path, output: Path) -> Study5Import:
    study = repo / "runs/hill5"
    inputs = study / "publish/inputs.csv"
    scores = study / "publish/clips.csv"
    sparse = study / "learned/sparse.json"
    with inputs.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    keys = {
        f"{prefix}{index:02}"
        for prefix, count in (("a", 12), ("c", 24), ("s", 24))
        for index in range(count)
    }
    if {row["key"] for row in rows} != keys or len(rows) != 60:
        raise ValueError(
            "Study 5 requires exactly twelve mixes and twenty-four guitar pairs"
        )
    timelines = json.loads(sparse.read_bytes())
    if set(timelines) != keys:
        raise ValueError("Sparse archive coverage differs from Study 5 inputs")
    with scores.open(newline="") as stream:
        score_rows = list(csv.DictReader(stream))
    datasets = {}
    for name in ("aam", "guitar"):
        root = repo / f"datasets/hill5-{name}"
        manifest = parse_manifest((root / "manifest.json").read_bytes())
        datasets[name] = root, {case.recording_id: case for case in manifest.cases}
    archives: dict[str, list[ArchivedPrediction]] = {
        kind.value: []
        for kind in (BaselineKind.SIGNAL, BaselineKind.FITTED, BaselineKind.SPARSE)
    }
    sources = [inputs, scores, sparse]
    cases = []
    expectations = []
    for row in rows:
        key = row["key"]
        root, selected = datasets["aam" if key.startswith("a") else "guitar"]
        case = selected[row["recording"]]
        job, audio = prepare_job(root, case)
        if (
            sha256(audio) != row["wav_sha256"]
            or case.prepared_pcm_sha256 != row["pcm_sha256"]
            or case.crop.start_frame != int(row["start_frame"])
            or case.crop.end_frame != int(row["end_frame"])
        ):
            raise ValueError(f"Study 5 audio identity changed: {key}")
        local_file = study / f"local/{key}.json"
        sources.append(local_file)
        local = json.loads(local_file.read_bytes())
        if local["pcm_sha256"] != case.prepared_pcm_sha256:
            raise ValueError(f"local archive audio identity differs: {key}")
        cases.append(
            Study5Case(
                key=key,
                root=str(root.resolve()),
                case_id=case.id,
                audio_sha256=sha256(audio),
            )
        )
        for name in archives:
            events = timelines[key] if name == "sparse" else local[name]
            prediction = parse_prediction(
                job,
                json.dumps(
                    {"v": 1, "task": TranscriptionTask.CHORDS, "events": events}
                ),
            )
            assert isinstance(prediction, ChordPrediction)
            archives[name].append(
                ArchivedPrediction(audio_sha256=sha256(audio), prediction=prediction)
            )
            expected = [
                item
                for item in score_rows
                if item["config"] == name and item["key"] == key
            ]
            if len(expected) != 1 or expected[0]["mode"] != "valid":
                raise ValueError(f"missing or ambiguous archived grade: {name}/{key}")
            metrics = {
                metric: float(expected[0][column])
                for column, metric in (
                    ("chord", "major_minor_accuracy"),
                    ("timing", "boundary_250ms_f1"),
                    ("tight", "boundary_100ms_f1"),
                    ("root", "root_accuracy"),
                    ("eligible", "major_minor_accuracy_eligible_seconds"),
                )
                if expected[0][column]
            }
            expectations.append(
                ReplayExpectation(key=key, model=f"{name}-replay", metrics=metrics)
            )
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    systems = []
    for name, predictions in archives.items():
        target = output / f"{name}.json"
        write_private_file(
            target,
            PredictionArchive(v=1, predictions=tuple(predictions)).model_dump_json(
                indent=2
            ),
        )
        systems.append(
            BaselineConfig(
                name=f"{name}-replay",
                kind=BaselineKind.ARCHIVE,
                archive=str(target.resolve()),
            )
        )
    write_private_file(
        output / "baselines.json",
        BaselineSet(v=1, systems=tuple(systems)).model_dump_json(indent=2),
    )
    result = Study5Import(
        v=1,
        cases=tuple(cases),
        expectations=tuple(expectations),
        sources=tuple(frozen_file(path) for path in sources),
    )
    write_private_file(output / "study5.json", result.model_dump_json(indent=2))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="One-time Study 5 archive import; run as python -m experiments.chord_baselines.study5."
    )
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = import_study5(args.repo, args.output)
    print(
        f"Imported {len(result.expectations)} predictions on {len(result.cases)} excerpts."
    )


if __name__ == "__main__":
    main()
