import hashlib
import io
import json
import struct
import wave
from copy import deepcopy
from pathlib import Path
from unittest.mock import create_autospec

import pytest

from evals.enums import DatasetSplit, ReferenceExclusion
from evals.manifest import load_manifest, prepare_audio, prepare_job, read_reference
from evals.schemas import ChordReference, MelodyReference, SourceCrop
from runner.controller import PREDICTION_PATH, run_attempt
from runner.enums import AgentInputMode
from runner.models import ModelAdapter
from runner.sandbox import CLIP_PATH, Sandbox
from runner.schemas import CompletedResult, ModelTurn, ModelUsage, Submit

CASE_ID = "124ebda266a24883ae171e3a39b02bf3"
OTHER_ID = "4fa79119209b475da43ecc534718d1b4"
FRAMES = struct.pack("<8h", 100, 200, -100, -200, 300, 400, 500, 600)
PRIVATE_TAG = b"private-piece-and-performer"
RATE = 8000


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def wav_bytes(frames: bytes, *, tag: bytes | None = None) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        audio.writeframes(frames)
    data = output.getvalue()
    if tag is not None:
        info = b"INFOINAM" + struct.pack("<I", len(tag)) + tag
        info += b"\x00" * (len(info) % 2)
        chunk = b"LIST" + struct.pack("<I", len(info)) + info
        data = (
            data[:4]
            + struct.pack("<I", len(data) + len(chunk) - 8)
            + (data[8:36] + chunk + data[36:])
        )
    return data


def write_manifest(root: Path, manifest: dict) -> None:
    (root / "manifest.json").write_text(json.dumps(manifest))


def write_reference(root: Path, name: str, reference: dict) -> dict[str, str]:
    raw = json.dumps(reference).encode()
    (root / name).write_bytes(raw)
    return {"id": name, "path": name, "sha256": sha256(raw)}


@pytest.fixture
def dataset(tmp_path):
    root = tmp_path / "datasets"
    root.mkdir()
    source = wav_bytes(FRAMES, tag=PRIVATE_TAG)
    (root / "private-original.wav").write_bytes(source)
    reference = write_reference(
        root,
        "private-answer.json",
        {
            "v": 1,
            "task": "chords",
            "events": [{"start": 0, "end": 2 / RATE, "chord": "N"}],
            "unscored": [
                {"start": 2 / RATE, "end": 3 / RATE, "reason": "unknown"},
                {"start": 3 / RATE, "end": 4 / RATE, "reason": "excluded"},
            ],
        },
    )
    manifest = {
        "v": 1,
        "dataset": "synthetic",
        "release": "1.0",
        "manifest_version": "2026-12-21",
        "provenance": "Generated samples and annotations",
        "usage_rights": "Synthetic test data",
        "preprocessing_version": 1,
        "cases": [
            {
                "id": CASE_ID,
                "recording_id": "private-recording",
                "group_id": "private-piece",
                "split": "development",
                "source_path": "private-original.wav",
                "source_sha256": sha256(source),
                "crop": {"start_frame": 2, "end_frame": 6},
                "task": "chords",
                "prepared_pcm_sha256": sha256(FRAMES[4:12]),
                "references": [reference],
            }
        ],
    }
    write_manifest(root, manifest)
    return root, manifest


def test_manifest_prepares_runner_inputs_and_private_reference(dataset):
    root, _ = dataset
    manifest = load_manifest(root)
    case = manifest.cases[0]
    assert case.split == DatasetSplit.DEVELOPMENT
    job, clip = prepare_job(root, case)
    assert job.model_dump(mode="json") == {
        "v": 1,
        "id": CASE_ID,
        "task": "chords",
        "duration_s": 4 / RATE,
    }
    assert clip == wav_bytes(FRAMES[4:12])
    assert PRIVATE_TAG not in clip
    reference = read_reference(root, case.references[0], job)
    assert isinstance(reference, ChordReference)
    assert reference.events[0].chord == "N"
    assert [span.reason for span in reference.unscored] == [
        ReferenceExclusion.UNKNOWN,
        ReferenceExclusion.EXCLUDED,
    ]


def test_only_job_and_clean_wav_reach_runner_candidate(dataset, tmp_path):
    root, _ = dataset
    case = load_manifest(root).cases[0]
    job, clip = prepare_job(root, case)
    sandbox = create_autospec(
        Sandbox,
        instance=True,
        spec_set=True,
        sandbox_id="sandbox",
        image_revision="image",
    )
    sandbox.read.return_value = json.dumps(
        {
            "v": 1,
            "task": "chords",
            "events": [{"start": 0, "end": job.duration_s, "chord": "C"}],
        }
    ).encode()
    model = create_autospec(
        ModelAdapter, instance=True, spec_set=True, supports_audio=True
    )
    model.name = "fake"
    model.respond.return_value = ModelTurn(
        action=Submit(), usage=ModelUsage(output_tokens=16)
    )
    result, _ = run_attempt(
        job,
        clip,
        model,
        lambda: sandbox,
        trace_root=tmp_path / "runs",
        trial_id="trial",
        input_mode=AgentInputMode.AUDIO_AND_TOOLS,
    )
    assert isinstance(result, CompletedResult)
    sandbox.upload.assert_called_once_with(CLIP_PATH, wav_bytes(FRAMES[4:12]))
    sandbox.read.assert_called_once_with(PREDICTION_PATH, max_bytes=1024 * 1024)
    sandbox.terminate.assert_called_once()
    model.respond.assert_called_once()
    request = model.respond.call_args
    assert request.kwargs["audio"] == clip
    assert "private" not in str(request.args)
    assert "private-answer" not in str(request.kwargs)
    assert PRIVATE_TAG not in request.kwargs["audio"]


@pytest.mark.parametrize("start,end", [(0, 1), (7, 8), (0, 8)])
def test_crop_edges(start, end):
    prepared = prepare_audio(
        wav_bytes(FRAMES, tag=PRIVATE_TAG),
        SourceCrop(start_frame=start, end_frame=end),
    )
    assert prepared.wav == wav_bytes(FRAMES[start * 2 : end * 2])
    assert prepared.duration_s == (end - start) / RATE


@pytest.mark.parametrize("start,end", [(-1, 4), (4, 4), (5, 4), (0, 9)])
def test_reject_invalid_crops(dataset, start, end):
    root, manifest = dataset
    manifest["cases"][0]["crop"] = {"start_frame": start, "end_frame": end}
    write_manifest(root, manifest)
    with pytest.raises(ValueError, match="crop|start_frame"):
        load_manifest(root)


@pytest.mark.parametrize(
    "field", ["source_sha256", "prepared_pcm_sha256", "reference_sha256"]
)
def test_reject_mismatched_hashes(dataset, field):
    root, manifest = dataset
    case = manifest["cases"][0]
    if field == "reference_sha256":
        case["references"][0]["sha256"] = "0" * 64
    else:
        case[field] = "0" * 64
    write_manifest(root, manifest)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_manifest(root)


@pytest.mark.parametrize("asset", ["source", "reference", "manifest"])
@pytest.mark.parametrize("escape", ["absolute", "parent", "symlink"])
def test_reject_paths_outside_dataset_root(dataset, asset, escape):
    root, manifest = dataset
    case = manifest["cases"][0]
    name = {
        "source": case["source_path"],
        "reference": case["references"][0]["path"],
        "manifest": "manifest.json",
    }[asset]
    outside = root.parent / name
    outside.write_bytes((root / name).read_bytes())
    if escape == "absolute":
        path = str(outside)
    elif escape == "parent":
        path = f"../{name}"
    else:
        path = "escape"
        (root / path).symlink_to(outside)
    if asset == "source":
        case["source_path"] = path
    elif asset == "reference":
        case["references"][0]["path"] = path
    write_manifest(root, manifest)
    with pytest.raises(ValueError, match="root"):
        load_manifest(root, path if asset == "manifest" else "manifest.json")


@pytest.mark.parametrize(
    "duplicate,expected",
    [
        ("group", "group"),
        ("recording", "recording"),
        ("source", "source SHA-256"),
        ("retagged_source", "source PCM"),
        ("same_crop", "prepared PCM"),
    ],
)
def test_reject_cross_split_leakage(dataset, duplicate, expected):
    root, manifest = dataset
    first = manifest["cases"][0]
    second = deepcopy(first)
    second.update(
        id=OTHER_ID,
        recording_id="alternate-recording",
        group_id="alternate-piece",
        split="held_out",
        source_path="alternate.wav",
    )
    alternate_frames = struct.pack("<8h", *range(8))
    tag = b"other tag"
    if duplicate == "group":
        second["group_id"] = first["group_id"]
    elif duplicate == "recording":
        second["recording_id"] = first["recording_id"]
    elif duplicate == "source":
        alternate_frames, tag = FRAMES, PRIVATE_TAG
    elif duplicate == "retagged_source":
        alternate_frames = FRAMES
        second["crop"] = {"start_frame": 0, "end_frame": 4}
    else:
        alternate_frames = b"\x00" * 4 + FRAMES[4:12] + b"\x00" * 4
    source = wav_bytes(alternate_frames, tag=tag)
    (root / second["source_path"]).write_bytes(source)
    second["source_sha256"] = sha256(source)
    crop = second["crop"]
    second["prepared_pcm_sha256"] = sha256(
        alternate_frames[crop["start_frame"] * 2 : crop["end_frame"] * 2]
    )
    manifest["cases"].append(second)
    write_manifest(root, manifest)
    with pytest.raises(ValueError, match=f"cross-split {expected} leakage"):
        load_manifest(root)

    second["split"] = "development"
    write_manifest(root, manifest)
    assert len(load_manifest(root).cases) == 2


def test_duplicate_case_id_is_rejected(dataset):
    root, manifest = dataset
    manifest["cases"].append(deepcopy(manifest["cases"][0]))
    write_manifest(root, manifest)
    with pytest.raises(ValueError, match="duplicate case ID"):
        load_manifest(root)


def test_prepare_job_rechecks_source_after_manifest_validation(dataset):
    root, _ = dataset
    case = load_manifest(root).cases[0]
    (root / case.source_path).write_bytes(wav_bytes(FRAMES))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        prepare_job(root, case)


def test_two_melody_references_remain_independent(dataset):
    root, manifest = dataset
    case = manifest["cases"][0]
    case["task"] = "melody"
    case["references"] = [
        write_reference(
            root,
            f"annotator-{index}.json",
            {
                "v": 1,
                "task": "melody",
                "events": [{"start": 1 / RATE, "end": 3 / RATE, "midi": pitch}],
            },
        )
        for index, pitch in enumerate((60.0, 60.5))
    ]
    write_manifest(root, manifest)
    loaded = load_manifest(root).cases[0]
    job, _ = prepare_job(root, loaded)
    references = [read_reference(root, ref, job) for ref in loaded.references]
    for reference, pitch in zip(references, (60.0, 60.5), strict=True):
        assert isinstance(reference, MelodyReference)
        assert reference.events[0].midi == pitch


@pytest.mark.parametrize(
    "reference,expected",
    [
        ({"v": 1, "task": "melody", "events": []}, "reference task"),
        (
            {
                "v": 1,
                "task": "chords",
                "events": [{"start": 0, "end": 5 / RATE, "chord": "C"}],
            },
            "reference span exceeds",
        ),
        (
            {
                "v": 1,
                "task": "chords",
                "events": [
                    {"start": 0, "end": 3 / RATE, "chord": "C"},
                    {"start": 2 / RATE, "end": 4 / RATE, "chord": "N"},
                ],
            },
            "reference spans overlap",
        ),
    ],
)
def test_reject_unaligned_references(dataset, reference, expected):
    root, manifest = dataset
    manifest["cases"][0]["references"] = [
        write_reference(root, "invalid-reference.json", reference)
    ]
    write_manifest(root, manifest)
    with pytest.raises(ValueError, match=expected):
        load_manifest(root)


def test_reject_truncated_wav():
    with pytest.raises(ValueError, match="truncated PCM"):
        prepare_audio(wav_bytes(FRAMES)[:-2], SourceCrop(start_frame=0, end_frame=7))


def test_reject_float_wav_instead_of_reinterpreting_as_integer_pcm():
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(4)
        audio.setframerate(RATE)
        audio.setformat(wave.WAVE_FORMAT_IEEE_FLOAT)
        audio.writeframes(struct.pack("<2f", 0.5, -0.5))
    with pytest.raises(ValueError, match="integer PCM WAV"):
        prepare_audio(output.getvalue(), SourceCrop(start_frame=0, end_frame=2))


def test_offline_chord_scoring_archives_reference_identity(dataset, tmp_path):
    from evals.score import score_attempt
    from runner.enums import ResultStatus, TranscriptionTask
    from runner.schemas import ChordEvent, ChordPrediction
    from runner.tracing import AttemptTrace

    root, manifest = dataset
    case = load_manifest(root).cases[0]
    job, _ = prepare_job(root, case)
    with AttemptTrace(tmp_path, "chord-score", job, "fake") as trace:
        trace.finish(
            CompletedResult(
                v=1,
                id=job.id,
                status=ResultStatus.COMPLETE,
                prediction=ChordPrediction(
                    v=1,
                    task=TranscriptionTask.CHORDS,
                    events=(ChordEvent(start=0, end=job.duration_s, chord="N"),),
                ),
            )
        )
    original = (trace.path / "result.json").read_bytes()
    report = score_attempt(root, trace.path)
    assert score_attempt(root, trace.path) == report
    assert (trace.path / "result.json").read_bytes() == original
    reference = report["references"][0]
    assert (
        reference["reference_sha256"] == manifest["cases"][0]["references"][0]["sha256"]
    )
    assert reference["grade"]["metrics"]["root_accuracy"] == 1
    assert reference["grade"]["metrics"]["labeled_coverage"] == 0.5
    assert len(list((trace.path / "evaluations").glob("*.json"))) == 1
    assert len(list((trace.path / "grades/chords").glob("*.json"))) == 1


def test_offline_melody_scoring_retains_both_annotators(dataset, tmp_path):
    from evals.score import score_attempt
    from runner.enums import ResultStatus, TranscriptionTask
    from runner.schemas import MelodyEvent, MelodyPrediction
    from runner.tracing import AttemptTrace

    root, manifest = dataset
    case_data = manifest["cases"][0]
    case_data["task"] = "melody"
    case_data["references"] = [
        write_reference(
            root,
            name,
            {
                "v": 1,
                "task": "melody",
                "events": [{"start": 0, "end": 4 / RATE, "midi": midi}],
            },
        )
        for name, midi in (("A1", 60), ("A2", 62))
    ]
    write_manifest(root, manifest)
    case = load_manifest(root).cases[0]
    job, _ = prepare_job(root, case)
    with AttemptTrace(tmp_path, "melody-score", job, "fake") as trace:
        trace.finish(
            CompletedResult(
                v=1,
                id=job.id,
                status=ResultStatus.COMPLETE,
                prediction=MelodyPrediction(
                    v=1,
                    task=TranscriptionTask.MELODY,
                    events=(MelodyEvent(start=0, end=job.duration_s, midi=60),),
                ),
            )
        )
    report = score_attempt(root, trace.path)
    assert score_attempt(root, trace.path) == report
    assert [ref["reference_id"] for ref in report["references"]] == ["A1", "A2"]
    assert [ref["grade"]["metrics"]["note_f1"] for ref in report["references"]] == [
        1,
        0,
    ]
    assert report["best_reference_id"] == "A1"
    assert report["annotator_agreement"]["metrics"]["note_f1"] == 0
    assert len(list((trace.path / "grades/melody").glob("*.json"))) == 2
