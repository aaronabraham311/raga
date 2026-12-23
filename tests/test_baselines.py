import io
import json
import socket
import sys
import wave
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evals.baselines import runtime
from evals.baselines.enums import BaselineKind
from evals.baselines.parsers import (
    lead_sheet,
    parse_archive,
    parse_baselines,
    parse_lab,
)
from evals.baselines.runtime import BaselineExecutor, Specialist
from evals.baselines.schemas import (
    ArchivedPrediction,
    BaselineConfig,
    BaselineSet,
    PredictionArchive,
)
from evals.enums import ExecutionKind, ExperimentMode, ExperimentStop
from evals.experiment import run_experiment
from evals.experiment_plan import frozen_file
from evals.schemas import ModelRoute, TrialPrompt
from evals.scorers.chord_labels import prediction_label
from runner.enums import TranscriptionTask
from runner.schemas import ChordEvent, ChordPrediction


@pytest.mark.parametrize(
    "label",
    [
        "C:maj",
        "F#:min",
        "Bb:7",
        "C:min7/5",
        "Ab:hdim7",
        "C:sus4(b7)",
        "D:maj9",
        "E:13",
        "N",
    ],
)
def test_specialist_labels_preserve_harmony_and_bass(label):
    from mir_eval.chord import encode

    actual = encode(prediction_label(lead_sheet(label)), reduce_extended_chords=True)
    expected = encode(label, reduce_extended_chords=True)
    assert actual[0] == expected[0] and actual[2] == expected[2]
    assert (actual[1] == expected[1]).all()


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "0 1 nonsense",
        "0 1 X",
        "0 1 C:maj\n0.5 2 D:min",
        "0 1 C:maj\n1.1 2 D:min",
        "0 nan C:maj",
        "0 0 C:maj",
        "0 10 C:maj",
        "0 1 C:maj\n2 3 G:maj",
        "0.1 2 C:maj",
    ],
)
def test_invalid_or_incomplete_specialist_output_rejected(raw):
    with pytest.raises(ValueError):
        parse_lab(raw, 2, 0.1)


@pytest.mark.parametrize("end", [1.98, 2.02])
def test_only_terminal_frame_is_bounded_and_raw_labels_unchanged(end):
    raw = f"0 1 C:maj\n1 {end} G:7/5"
    prediction = parse_lab(raw, 2, 0.1)
    assert prediction.events[-1].end == 2
    assert prediction.events[-1].chord == "G7/D"
    assert raw.endswith("G:7/5")


def _archive_plan(pilot, tmp_path, *, omit_first=False):
    plan, _, _ = pilot
    predictions = tuple(
        ArchivedPrediction(
            audio_sha256=clip.wav_sha256,
            prediction=ChordPrediction(
                v=1,
                task=TranscriptionTask.CHORDS,
                events=(ChordEvent(start=0, end=clip.job.duration_s, chord="A"),),
            ),
        )
        for clip in plan.clips
    )
    path = tmp_path / "predictions.json"
    path.write_text(
        PredictionArchive(
            v=1, predictions=predictions[1:] if omit_first else predictions
        ).model_dump_json()
    )
    config = BaselineConfig(
        name="saved",
        kind=BaselineKind.ARCHIVE,
        archive=str(path),
        assets=(frozen_file(path),),
    )
    settings = BaselineSet(v=1, systems=(config,))
    plan = plan.model_copy(
        update={
            "execution": ExecutionKind.LOCAL_BASELINE,
            "inputs": (*plan.inputs, frozen_file(path)),
            "routes": (ModelRoute(model="saved", provider="local"),),
            "clips": tuple(
                clip.model_copy(
                    update={
                        "prompts": (
                            TrialPrompt(
                                condition="baseline",
                                text="Recognize concert-pitch chords.",
                            ),
                        )
                    }
                )
                for clip in plan.clips
            ),
        }
    )
    return plan, settings


def test_local_runner_resumes_and_regrades_without_network_or_new_inference(
    pilot, tmp_path, monkeypatch
):
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )
    plan, settings = _archive_plan(pilot, tmp_path)
    root = tmp_path / "run"
    executor = BaselineExecutor(settings, root / "baselines")
    first = run_experiment(
        root, plan, mode=ExperimentMode.RUN, executor=executor, max_trials=3
    )
    assert first.complete == first.scored == first.dispatched == 3
    assert first.stop_reason == ExperimentStop.TRIAL_LIMIT
    original = {
        path: path.read_bytes() for path in (root / "attempts").rglob("result.json")
    }
    second = run_experiment(root, plan, mode=ExperimentMode.RUN, executor=executor)
    assert second.complete == second.scored == 6
    assert second.dispatched == 3 and second.known_model_cost_usd == 0
    assert all(path.read_bytes() == content for path, content in original.items())
    for mode in (ExperimentMode.REPLAY, ExperimentMode.SCORE_ONLY):
        report = run_experiment(root, plan, mode=mode)
        assert report.dispatched == 0 and report.complete == report.scored == 6
    assert len(list((root / "baselines/receipts").rglob("*.json"))) == 6


def test_missing_prediction_is_visible_failure_with_zero_cost_and_other_cases_continue(
    pilot, tmp_path
):
    plan, settings = _archive_plan(pilot, tmp_path, omit_first=True)
    root = tmp_path / "run"
    report = run_experiment(
        root,
        plan,
        mode=ExperimentMode.RUN,
        executor=BaselineExecutor(settings, root / "baselines"),
    )
    assert report.failed == 1 and report.complete == report.scored == 5
    assert report.unresolved == report.known_model_cost_usd == 0
    assert report.dispatched == 6


def test_local_assets_cannot_drift_on_resume(pilot, tmp_path):
    plan, settings = _archive_plan(pilot, tmp_path)
    path = Path(settings.systems[0].archive)
    path.write_text(path.read_text() + " ")
    with pytest.raises(ValueError, match="asset changed"):
        BaselineExecutor(settings, tmp_path / "run")
    with pytest.raises(ValueError, match="frozen input changed"):
        run_experiment(tmp_path / "run", plan)


def test_local_dispatch_does_not_accept_provider_budget(pilot, tmp_path):
    plan, settings = _archive_plan(pilot, tmp_path)
    with pytest.raises(ValueError, match="do not accept a provider budget"):
        run_experiment(
            tmp_path / "run",
            plan,
            mode=ExperimentMode.RUN,
            executor=BaselineExecutor(settings, tmp_path),
            budget_usd=1,
            estimated_attempt_cost_usd=0.01,
        )


def test_duplicate_baselines_and_audio_identities_rejected():
    system = {"name": "same", "kind": "signal"}
    with pytest.raises(ValueError, match="duplicate baseline"):
        parse_baselines(json.dumps({"v": 1, "systems": [system, system]}))
    item = ArchivedPrediction(
        audio_sha256="a" * 64,
        prediction=ChordPrediction(
            v=1,
            task=TranscriptionTask.CHORDS,
            events=(ChordEvent(start=0, end=1, chord="N"),),
        ),
    )
    with pytest.raises(ValueError, match="duplicate archived audio"):
        parse_archive(
            PredictionArchive(v=1, predictions=(item, item)).model_dump_json()
        )


def test_specialist_protocol_retains_worker_and_passes_only_audio(
    tmp_path, monkeypatch
):
    worker_file = tmp_path / "worker.py"
    worker_file.write_text(
        "import json, sys\nfrom pathlib import Path\nfor line in sys.stdin:\n request=json.loads(line)\n assert set(request)=={'audio'}\n assert Path(request['audio']).read_bytes()==b'prepared-wave'\n print(json.dumps({'lab':'0 1 C:maj','initialization_s':0.1}),flush=True)\n"
    )
    monkeypatch.setattr(runtime, "WORKER", worker_file)
    config = BaselineConfig(
        name="test",
        kind=BaselineKind.BTC,
        checkout=str(tmp_path),
        python=sys.executable,
    )
    wave_file = tmp_path / "audio.wav"
    wave_file.write_bytes(b"prepared-wave")
    worker = Specialist(config, tmp_path / "logs")
    try:
        for _ in range(2):
            assert worker.predict(wave_file).lab == "0 1 C:maj"
        assert worker.process.poll() is None
    finally:
        worker.close()
    assert worker.process.poll() is not None


def test_specialist_timeout_stops_its_process(tmp_path, monkeypatch):
    worker_file = tmp_path / "worker.py"
    worker_file.write_text("import time\ntime.sleep(5)\n")
    monkeypatch.setattr(runtime, "WORKER", worker_file)
    config = BaselineConfig(
        name="test",
        kind=BaselineKind.BTC,
        checkout=str(tmp_path),
        python=sys.executable,
        timeout_s=0.1,
    )
    worker = Specialist(config, tmp_path / "logs")
    with pytest.raises(TimeoutError):
        worker.predict(tmp_path / "audio.wav")
    assert worker.process.poll() is not None


def test_local_request_rejects_missing_audio_before_inference(pilot, tmp_path):
    from evals.experiment import _request
    from evals.experiment_plan import trial_ledger

    plan, settings = _archive_plan(pilot, tmp_path)
    trial = trial_ledger(plan)[0]
    clip = next(clip for clip in plan.clips if clip.case.id == trial.case_id)
    request = _request(trial, clip, plan).model_copy(update={"audio": None})
    with pytest.raises(ValueError, match="audio only"):
        BaselineExecutor(settings, tmp_path)(request)


def test_frozen_acoustic_models_return_valid_timeline_on_synthetic_audio():
    from evals.baselines.signal_model import predict

    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        output.writeframes(b"\1\0" * 32000)
    prediction = runtime.normalize_local(predict(stream.getvalue()), 4)
    assert prediction.events[0].start == 0 and prediction.events[-1].end == 4
    assert all(prediction_label(event.chord) != "X" for event in prediction.events)


def test_freezing_preserves_virtual_environment_interpreter_symlink(tmp_path):
    from evals.baselines.planning import _absolute

    executable = tmp_path / "venv-python"
    executable.symlink_to(sys.executable)
    assert _absolute("venv-python", tmp_path) == str(executable)
    assert _absolute("venv-python", tmp_path) != str(executable.resolve())


def test_local_executor_exception_is_zero_cost_and_other_cases_continue(
    pilot, tmp_path
):
    plan, _ = _archive_plan(pilot, tmp_path)

    class BrokenLocal:
        execution = ExecutionKind.LOCAL_BASELINE

        def __call__(self, request):
            raise ValueError("broken local model")

    report = run_experiment(
        tmp_path / "broken", plan, mode=ExperimentMode.RUN, executor=BrokenLocal()
    )
    assert report.failed == report.dispatched == 6
    assert report.unresolved == report.known_model_cost_usd == 0


def test_interrupted_local_inference_resumes_without_billing_reconciliation(
    pilot, tmp_path
):
    plan, settings = _archive_plan(pilot, tmp_path)

    class InterruptedLocal:
        execution = ExecutionKind.LOCAL_BASELINE

        def __call__(self, request):
            raise KeyboardInterrupt()

    root = tmp_path / "interrupted"
    with pytest.raises(KeyboardInterrupt):
        run_experiment(root, plan, mode=ExperimentMode.RUN, executor=InterruptedLocal())
    preview = run_experiment(root, plan)
    assert preview.unresolved == 0
    report = run_experiment(
        root,
        plan,
        mode=ExperimentMode.RUN,
        executor=BaselineExecutor(settings, root / "baselines"),
        retry_failed=True,
    )
    assert report.complete == report.scored == 6
    assert report.unresolved == report.known_model_cost_usd == 0


def test_report_groups_are_explicit_and_complete(pilot, tmp_path):
    from evals.baselines.parsers import parse_report_groups
    from evals.baselines.reporting import summarize

    plan, settings = _archive_plan(pilot, tmp_path)
    root = tmp_path / "grouped"
    run_experiment(
        root,
        plan,
        mode=ExperimentMode.RUN,
        executor=BaselineExecutor(settings, root / "baselines"),
    )
    default = summarize(root, settings)
    assert [row.stratum for row in default] == ["AAM"]
    assignments = [
        {
            "dataset": clip.dataset,
            "recording_id": clip.case.recording_id,
            "group": "custom-solo" if index % 2 else "custom-backing",
        }
        for index, clip in enumerate(plan.clips)
    ]
    groups = parse_report_groups(json.dumps({"v": 1, "assignments": assignments}))
    assert {row.stratum for row in summarize(root, settings, groups)} == {
        "custom-solo",
        "custom-backing",
    }
    assert sum(row.scored for row in summarize(root, settings, groups)) == 6
    with pytest.raises(ValueError, match="exactly"):
        summarize(
            root,
            settings,
            parse_report_groups(json.dumps({"v": 1, "assignments": assignments[:-1]})),
        )
    with pytest.raises(ValueError, match="duplicate"):
        parse_report_groups(
            json.dumps({"v": 1, "assignments": assignments + assignments[:1]})
        )


def test_setup_manifest_checksums_and_optional_chordformer_are_pinned():
    from evals.baselines.bootstrap import ASSETS, _verified
    from evals.baselines.parsers import parse_setup_manifest

    manifest = parse_setup_manifest((ASSETS / "manifest.json").read_bytes())
    assert manifest.python == "3.10.13"
    assert {source.kind for source in manifest.systems} == {
        BaselineKind.BTC,
        BaselineKind.CHORDFORMER,
        BaselineKind.BASIC_PITCH,
        BaselineKind.RILEY_FL,
        BaselineKind.RILEY_GAPS,
    }
    for source in manifest.systems:
        _verified(ASSETS / source.patch, source.patch_sha256)
        _verified(ASSETS / source.requirements, source.requirements_sha256)
        assert (
            len(source.checkpoints)
            == {
                BaselineKind.BTC: 2,
                BaselineKind.CHORDFORMER: 5,
                BaselineKind.BASIC_PITCH: 1,
                BaselineKind.RILEY_FL: 1,
                BaselineKind.RILEY_GAPS: 1,
            }[source.kind]
        )


def test_setup_rejects_unsupported_platform_before_writing(tmp_path, monkeypatch):
    from evals.baselines import bootstrap

    monkeypatch.setattr(bootstrap.platform, "system", lambda: "unsupported")
    with pytest.raises(ValueError, match="macOS arm64"):
        bootstrap.setup_baselines(tmp_path / "untouched")
    assert not (tmp_path / "untouched").exists()


def test_setup_rejects_wrong_local_weights_before_download_or_writes(
    tmp_path, monkeypatch
):
    from evals.baselines import bootstrap

    monkeypatch.setattr(bootstrap.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(bootstrap.platform, "machine", lambda: "arm64")
    (tmp_path / "fitted.npy").write_bytes(b"incorrect-weights")
    with pytest.raises(ValueError, match="checksum mismatch"):
        bootstrap.setup_baselines(tmp_path / "untouched", local_weights=tmp_path)
    assert not (tmp_path / "untouched").exists()


def test_gitignore_preserves_setup_source_and_excludes_generated_assets():
    import subprocess

    root = Path(__file__).resolve().parents[1]
    paths = [
        "raga-baselines/BTC-ISMIR19/test/btc_model.pt",
        "scratch-checkpoint.sdict",
        "evals/baselines/setup/manifest.json",
        "evals/baselines/setup/btc.requirements.lock",
        "evals/baselines/bootstrap.py",
        "experiments/source-player.html",
    ]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin"],
        input="\n".join(paths),
        text=True,
        capture_output=True,
        cwd=root,
        check=False,
    )
    assert result.stdout.splitlines() == paths[:2]


def test_study_import_is_not_a_permanent_baseline_command(monkeypatch):
    from evals.baselines.__main__ import main

    monkeypatch.setattr(sys, "argv", ["baselines", "import-study5"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2


def test_setup_preserves_unmanaged_metadata(tmp_path, monkeypatch):
    from evals.baselines import bootstrap

    monkeypatch.setattr(bootstrap.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(bootstrap.platform, "machine", lambda: "arm64")
    path = tmp_path / "setup.json"
    path.write_text('{"important":"existing local inventory"}')
    before = path.read_bytes()
    with pytest.raises(ValueError, match="not managed"):
        bootstrap.setup_baselines(tmp_path)
    assert path.read_bytes() == before
    assert not (tmp_path / "BTC-ISMIR19").exists()
