import io
import json
import socket
import sys
import wave
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evals.baselines import runtime
from evals.baselines.bootstrap import setup_baselines
from evals.baselines.enums import BaselineKind
from evals.baselines.parsers import (
    parse_archive,
    parse_note_events,
    parse_worker_response,
)
from evals.baselines.runtime import BaselineExecutor
from evals.baselines.schemas import (
    BaselineConfig,
    BaselineReceipt,
    BaselineSet,
    BasicPitchSettings,
)
from evals.schemas import ModelRoute, NoteReferenceEvent, NotesReference, TrialRequest
from evals.scorers.notes import score_notes
from runner.enums import ResultStatus, TranscriptionTask
from runner.schemas import NotesPrediction, TranscriptionJob


def _request() -> TrialRequest:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\0" * 8000)
    return TrialRequest(
        trial_id="a" * 64,
        job=TranscriptionJob(
            v=1, id="synthetic-notes", task=TranscriptionTask.NOTES, duration_s=1
        ),
        audio=stream.getvalue(),
        prompt="Transcribe notes.",
        route=ModelRoute(model="basic_pitch", provider="local"),
    )


def _worker(
    tmp_path: Path,
    monkeypatch,
    notes: list[dict],
    *,
    malformed=False,
    riley=False,
    serialization="onnx",
):
    script = tmp_path / "trusted-worker.py"
    payload = json.dumps(notes)
    extra = (
        "assert '--riley' in sys.argv and '--melodia-trick' not in sys.argv\n"
        "assert sys.argv[sys.argv.index('--checkpoint')+1].endswith('test.pth')\n"
        if riley
        else ""
    )
    script.write_text(
        "import argparse,hashlib,json,sys\n"
        "from pathlib import Path\n"
        "p=argparse.ArgumentParser();p.add_argument('--output-root');args,_=p.parse_known_args()\n"
        "root=Path(args.output_root);root.mkdir(parents=True,exist_ok=True)\n"
        f"{extra}"
        "for line in sys.stdin:\n"
        " request=json.loads(line);assert set(request)=={'audio'}\n"
        " assert Path(request['audio']).read_bytes()[:4]==b'RIFF'\n"
        " output=root/'native.npz';output.write_bytes(b'trusted-activation-fixture')\n"
        f" notes=json.loads({payload!r})\n"
        f" serialization={serialization!r}\n"
        " value={'notes':notes,'native_output':{'path':str(output),'sha256':hashlib.sha256(output.read_bytes()).hexdigest()},'runtime':{'serialization':serialization,'engine_version':'fixture','package_version':'fixture','platform':'fixture','machine':'fixture'},'preprocessing_s':None,'inference_s':0.2,'decoding_s':0.1,'inference_includes_preprocessing':True}\n"
        + (
            " print('{bad-json',flush=True)\n"
            if malformed
            else " print(json.dumps(value),flush=True)\n"
        )
    )
    monkeypatch.setattr(runtime, "NOTE_WORKER", script)
    config = BaselineConfig(
        name="basic_pitch",
        kind=BaselineKind.BASIC_PITCH,
        checkout=str(tmp_path),
        python=sys.executable,
        basic_pitch=BasicPitchSettings(checkpoint=str(tmp_path / "fixture.onnx")),
    )
    return BaselineSet(v=1, systems=(config,))


def _native(start: float, end: float, midi: float) -> dict:
    return {
        "start": start,
        "end": end,
        "midi": midi,
        "amplitude": 0.7,
        "pitch_bends": [0, 1],
    }


def test_note_executor_preserves_overlaps_retriggers_raw_output_and_runtime(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("no network"))
    )
    notes = [
        _native(0.6, 0.9, 60.25),
        _native(0.1, 0.8, 60.25),
        _native(0.1, 0.5, 64.0),
        _native(0.1, 0.8, 60.25),
    ]
    settings = _worker(tmp_path, monkeypatch, notes)
    root = tmp_path / "run"
    executor = BaselineExecutor(settings, root)
    try:
        result = executor(_request())
    finally:
        executor.close()
    assert result.result.status == ResultStatus.COMPLETE
    assert isinstance(result.result.prediction, NotesPrediction)
    actual = result.result.prediction.events
    assert [(event.start, event.midi) for event in actual] == [
        (0.1, 60.25),
        (0.1, 60.25),
        (0.1, 64.0),
        (0.6, 60.25),
    ]
    assert result.usage.cost_usd == 0
    receipt_path = next((root / "receipts").rglob("*.json"))
    receipt = BaselineReceipt.model_validate_json(receipt_path.read_bytes())
    assert receipt.native_notes is not None
    assert receipt.native_output is not None
    assert len(receipt.native_notes) == 4
    assert receipt.native_notes[0].pitch_bends == (0, 1)
    assert receipt.native_notes[0].midi == 60.25
    assert receipt.raw_worker_json is not None
    assert json.loads(receipt.raw_worker_json)["notes"] == notes
    assert (
        Path(receipt.native_output.path).read_bytes() == b"trusted-activation-fixture"
    )
    assert receipt.preprocessing_s is None
    assert receipt.inference_includes_preprocessing
    assert receipt.decoding_s == 0.1


def test_empty_note_prediction_is_complete_not_failure(tmp_path, monkeypatch):
    executor = BaselineExecutor(_worker(tmp_path, monkeypatch, []), tmp_path / "run")
    try:
        result = executor(_request())
    finally:
        executor.close()
    assert result.result.status == ResultStatus.COMPLETE
    assert result.result.prediction.events == ()


def test_native_conversion_round_trips_through_common_scorer(tmp_path, monkeypatch):
    notes = [
        _native(0.6, 0.9, 60.25),
        _native(0.1, 0.8, 60.25),
        _native(0.1, 0.5, 64.0),
    ]
    executor = BaselineExecutor(
        _worker(tmp_path, monkeypatch, [*notes, notes[1]]), tmp_path / "run"
    )
    try:
        result = executor(_request())
    finally:
        executor.close()
    assert result.result.status == ResultStatus.COMPLETE
    assert isinstance(result.result.prediction, NotesPrediction)
    reference = NotesReference(
        v=1,
        task=TranscriptionTask.NOTES,
        crop_start_s=0,
        events=tuple(
            NoteReferenceEvent(
                start=note["start"],
                end=note["end"],
                midi=note["midi"],
                source_start=note["start"],
                source_end=note["end"],
                track=0,
                source_index=index,
                onset_censored=False,
                offset_censored=False,
            )
            for index, note in enumerate(notes)
        ),
    )
    prediction = result.result.prediction
    first = score_notes(reference, prediction.events, 1)
    restored = NotesPrediction.model_validate_json(prediction.model_dump_json())
    second = score_notes(reference, restored.events, 1)
    assert first == second
    assert first.metrics["note_matches"] == 3
    assert first.metrics["note_prediction_count"] == 4
    assert first.metrics["note_f1"] == pytest.approx(6 / 7)


def test_hidden_early_note_overrun_fails_without_discarding_native_evidence(
    tmp_path, monkeypatch
):
    notes = [_native(0.1, 1.2, 60.0), _native(0.8, 0.9, 64.0)]
    root = tmp_path / "run"
    executor = BaselineExecutor(_worker(tmp_path, monkeypatch, notes), root)
    try:
        result = executor(_request())
    finally:
        executor.close()
    assert result.result.status == ResultStatus.FAILED
    receipt = BaselineReceipt.model_validate_json(
        next((root / "receipts").rglob("*.json")).read_bytes()
    )
    assert receipt.prediction is None
    assert receipt.native_notes is not None
    assert len(receipt.native_notes) == 2
    assert receipt.native_notes[0].end == 1.2
    assert receipt.native_output is not None and receipt.error


def test_malformed_worker_output_remains_in_failure_receipt(tmp_path, monkeypatch):
    root = tmp_path / "run"
    executor = BaselineExecutor(
        _worker(tmp_path, monkeypatch, [], malformed=True), root
    )
    try:
        result = executor(_request())
    finally:
        executor.close()
    assert result.result.status == ResultStatus.FAILED
    receipt = BaselineReceipt.model_validate_json(
        next((root / "receipts").rglob("*.json")).read_bytes()
    )
    assert receipt.raw_worker_json == "{bad-json"


def test_note_model_rejects_chord_task_before_worker_creation(tmp_path, monkeypatch):
    settings = _worker(tmp_path, monkeypatch, [])
    monkeypatch.setattr(
        runtime,
        "Specialist",
        MagicMock(side_effect=AssertionError("unexpected worker")),
    )
    request = _request()
    request = request.model_copy(
        update={
            "job": request.job.model_copy(update={"task": TranscriptionTask.CHORDS})
        }
    )
    result = BaselineExecutor(settings, tmp_path / "run")(request)
    assert result.result.status == ResultStatus.FAILED


@pytest.mark.parametrize("payload", [{}, {"lab": "0 1 N", "notes": []}, {"notes": []}])
def test_invalid_note_worker_envelopes_rejected(payload):
    with pytest.raises(ValueError):
        parse_worker_response(json.dumps(payload).encode())


def test_note_conversion_requires_native_events():
    response = parse_worker_response(b'{"lab":"0 1 N"}')
    with pytest.raises(ValueError, match="native events"):
        parse_note_events(_request().job, response)


@pytest.mark.parametrize("task", ["notes", "melody"])
def test_archive_supports_polyphonic_notes_without_adding_melody_baselines(task):
    raw = json.dumps(
        {
            "v": 1,
            "predictions": [
                {
                    "audio_sha256": "a" * 64,
                    "prediction": {"v": 1, "task": task, "events": []},
                }
            ],
        }
    )
    if task == "notes":
        assert isinstance(parse_archive(raw).predictions[0].prediction, NotesPrediction)
    else:
        with pytest.raises(ValueError):
            parse_archive(raw)


def test_note_setup_rejects_mixed_selection_before_writing(tmp_path):
    with pytest.raises(ValueError, match="note-only"):
        setup_baselines(tmp_path / "untouched", notes_only=True, with_chordformer=True)
    assert not (tmp_path / "untouched").exists()


def test_riley_is_opt_in_and_requires_note_setup(tmp_path):
    with pytest.raises(ValueError, match="requires --notes-only"):
        setup_baselines(tmp_path / "untouched", with_riley=True)
    assert not (tmp_path / "untouched").exists()


@pytest.mark.parametrize(
    ("kind", "filename"),
    [
        (BaselineKind.RILEY_FL, "guitar-fl.pth"),
        (BaselineKind.RILEY_GAPS, "guitar-gaps-paper-version-12200_iterations.pth"),
    ],
)
def test_riley_rejects_replaced_weights_before_launch(tmp_path, kind, filename):
    from evals.baselines.planning import riley_checkpoint

    (tmp_path / filename).write_bytes(b"wrong state dict")
    config = BaselineConfig(
        name=kind.value,
        kind=kind,
        checkout=str(tmp_path),
        requirements=str(tmp_path / "requirements.lock"),
    )
    with pytest.raises(ValueError, match=f"wrong checkpoint for {kind.value}"):
        riley_checkpoint(config)


@pytest.mark.parametrize("kind", [BaselineKind.RILEY_FL, BaselineKind.RILEY_GAPS])
@pytest.mark.parametrize("serialization", ["pytorch", "onnx"])
def test_riley_uses_audio_only_note_worker_and_checks_runtime(
    tmp_path, monkeypatch, kind, serialization
):
    settings = _worker(
        tmp_path,
        monkeypatch,
        [_native(0.1, 0.5, 60), _native(0.1, 0.5, 64)],
        riley=True,
        serialization=serialization,
    )
    monkeypatch.setattr(
        runtime, "riley_checkpoint", lambda config: tmp_path / "test.pth"
    )
    system = settings.systems[0].model_copy(
        update={"kind": kind, "name": kind.value, "basic_pitch": None}
    )
    request = _request().model_copy(
        update={"route": ModelRoute(model=kind.value, provider="local")}
    )
    root = tmp_path / "run"
    executor = BaselineExecutor(BaselineSet(v=1, systems=(system,)), root)
    try:
        result = executor(request)
    finally:
        executor.close()
    receipt = BaselineReceipt.model_validate_json(
        next((root / "receipts").rglob("*.json")).read_bytes()
    )
    assert receipt.kind == kind
    if serialization == "pytorch":
        assert result.result.status == ResultStatus.COMPLETE
        assert isinstance(result.result.prediction, NotesPrediction)
        assert [n.midi for n in result.result.prediction.events] == [60, 64]
        assert receipt.native_output and receipt.runtime
        assert receipt.runtime.serialization == "pytorch"
    else:
        assert result.result.status == ResultStatus.FAILED
        assert "unexpected runtime" in result.result.error.message
