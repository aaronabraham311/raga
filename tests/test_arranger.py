import json
from unittest.mock import patch

import pytest

from runner import arranger
from runner.arranger_batch import Budget, freeze
from runner.modal_sandbox import ModalSandbox
from runner.sandbox import CLIP_PATH
from scripts.sandbox_smoke import synthetic_wav


def test_prompt_preserves_autonomy_and_persistence(tmp_path):
    text, packet = arranger.prompt(291, [], tmp_path)
    assert packet is None
    assert "interpreter persists" in text
    assert "fresh Python interpreter" not in text
    assert "291.000000s" in text and "21 actions left" in text
    assert "ANY audio" in text
    assert "listen(" in text and "submit(" in text


def test_experiment_feedback_preserves_slash_chords_and_anonymous_filenames():
    text = "B084: F#/A/C# | F#/G#/D\nsong.wav: 22050 Hz"
    assert arranger.clean(text) == text
    assert "/Users/" not in arranger.clean("/Users/example/private/file.txt")


def test_arranger_can_match_local_numerical_thread_limits():
    with (
        patch("runner.modal_sandbox.modal.App.lookup"),
        patch("runner.modal_sandbox.modal.Image.debian_slim"),
        patch("runner.modal_sandbox.modal.Sandbox.create") as create,
    ):
        ModalSandbox.create(
            persistent_python=True,
            command_timeout_seconds=65,
            memory_limit_mib=1536,
            single_threaded=True,
        )
    options = create.call_args.kwargs
    assert options["env"] == dict(
        OPENBLAS_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1", OMP_NUM_THREADS="1"
    )
    assert options["memory"] == (1536, 1536)


def test_only_requested_audio_is_attached(tmp_path):
    audio = synthetic_wav()
    (tmp_path / "0.wav").write_bytes(audio)
    history = [
        dict(
            turn=0,
            action="run_python",
            output="",
            code="",
            packet=arranger.digest(audio),
            play=["song.wav", 0, 1],
        )
    ]
    _, packet = arranger.prompt(291, history, tmp_path)
    assert packet == audio
    history.append(dict(turn=1, action="run_python", output="", code=""))
    assert arranger.prompt(291, history, tmp_path)[1] is None


class Sandbox:
    sandbox_id = "synthetic"
    image_revision = "synthetic-image"
    terminated = False

    def upload(self, path, data):
        assert path == CLIP_PATH

    def terminate(self):
        self.terminated = True


def test_loop_feedback_submission_and_teardown(tmp_path, monkeypatch):
    sandbox = Sandbox()
    actions = iter(
        [
            (1, "NameError", None),
            (0, "", {"listen": ["song.wav", 0, 1]}),
            (0, "", {"submit": "part.json"}),
        ]
    )
    score = dict(
        capo=0, guide="Test", events=[[i * 0.09, 1, 0, 0.05, 0.5] for i in range(10)]
    )

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            return next(actions)

        def artifact(self, path, *, playback=None):
            return synthetic_wav() if playback else json.dumps(score).encode()

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    calls = []

    def request(text, audio, limit):
        calls.append((text, audio, limit))
        return "```python\npass\n```", "test"

    result = arranger.run_arrangement(
        synthetic_wav(),
        "test",
        tmp_path / "attempt",
        request,
        create_sandbox=lambda: sandbox,
    )
    assert result["status"] == "complete" and sandbox.terminated
    assert (
        calls[0][1] is None and calls[1][1] is None and calls[2][1].startswith(b"RIFF")
    )
    assert all(call[2] == 16384 for call in calls)
    assert "NameError" in calls[1][0]
    assert (tmp_path / "attempt/guitar.wav").is_file()
    with pytest.raises(ValueError, match="fresh attempt"):
        arranger.run_arrangement(synthetic_wav(), "test", tmp_path / "attempt", request)


def test_failure_always_terminates(tmp_path, monkeypatch):
    sandbox = Sandbox()

    class Studio:
        def __init__(self, remote):
            pass

        def prepare(self):
            raise RuntimeError("fixture setup error")

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    with pytest.raises(RuntimeError, match="fixture setup error"):
        arranger.run_arrangement(
            synthetic_wav(),
            "test",
            tmp_path / "attempt",
            None,
            create_sandbox=lambda: sandbox,
        )
    assert sandbox.terminated
    assert (
        json.loads((tmp_path / "attempt/session.json").read_text())["status"]
        == "failed"
    )


def test_budget_blocks_unknown_and_total_overshoot(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "runner.arrangement.model.api",
        lambda path: {
            "data": dict(total_credits=100, total_usage=0, limit_remaining=100)
        },
    )
    budget = Budget(tmp_path, 2)
    budget.reserve("modal", 0.5, modal=True)
    budget.reserve("one", 1)
    with pytest.raises(RuntimeError, match="insufficient"):
        budget.reserve("two", 1)
    budget.settle("one", None)
    with pytest.raises(RuntimeError, match="Unknown billing"):
        budget.reserve("two", 0.1)
    budget.settle("one", 0.2)
    budget.reserve("two", 1)
    with pytest.raises(ValueError, match="already dispatched"):
        budget.reserve("two", 0.1)


def test_plan_freezes_recordings_and_code(tmp_path):
    audio = tmp_path / "song.wav"
    audio.write_bytes(synthetic_wav())
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([dict(id="song01", title="Test", path=str(audio))]))
    root = tmp_path / "batch"
    plan = freeze(root, manifest)
    assert len(plan["models"]) == 3 and plan["persistent_python"]
    assert plan["songs"][0]["sha256"] == arranger.digest(audio.read_bytes())
    assert freeze(root, manifest) == plan
    manifest.write_text(
        json.dumps([dict(id="song01", title="Changed", path=str(audio))])
    )
    with pytest.raises(ValueError, match="Frozen inputs"):
        freeze(root, manifest)


def test_export_rejects_remote_size_before_reading_chunks():
    class Remote:
        def run(self, *args):
            return 0

        def read(self, path, **kwargs):
            assert path.endswith(".json")
            return json.dumps(dict(size=1, chunks=100000, sha256="bad")).encode()

    with pytest.raises(ValueError, match="Invalid export size"):
        arranger.ModalStudio(Remote()).artifact("part.json")


def test_transport_bounds_json_and_ignores_leading_padding(monkeypatch):
    from runner.arranger_batch import api

    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-test-key")
    received = []

    class Response:
        headers = {"X-Generation-Id": "synthetic-generation"}

        def __init__(self, chunks):
            self.chunks = iter(chunks)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, limit):
            return next(self.chunks, b"")

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: Response([b" " * 65536] * 80 + [b'{"data":42}']),
    )
    assert api("synthetic", {}, progress=received.append) == {"data": 42}
    assert received == ["synthetic-generation"]
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: Response([b'{"data":"'] + [b"x" * 65536] * 260),
    )
    with pytest.raises(ValueError, match="JSON response exceeds"):
        api("synthetic", {})


def test_recovery_requires_matching_outputs_before_any_model_call(
    tmp_path, monkeypatch
):
    previous = tmp_path / "previous"
    previous.mkdir()
    audio = synthetic_wav()
    (previous / "session.json").write_text(
        json.dumps(dict(model="test", source_sha256=arranger.digest(audio)))
    )
    (previous / "history.json").write_text(
        json.dumps([dict(turn=0, code="print(1)", output="1\n", exit=0)])
    )
    sandbox = Sandbox()

    class Studio:
        def __init__(self, remote):
            pass

        def prepare(self):
            pass

        def execute(self, code):
            return 0, "different output", None

    monkeypatch.setattr(arranger, "ModalStudio", Studio)

    def request(*args):
        raise AssertionError("Recovery mismatch must stop before inference")

    with pytest.raises(RuntimeError, match="Recovery output differs"):
        arranger.run_arrangement(
            audio,
            "test",
            tmp_path / "new",
            request,
            create_sandbox=lambda: sandbox,
            resume_from=previous,
        )
    assert sandbox.terminated


def test_completed_batch_recovery_never_repeats_inference(tmp_path, monkeypatch):
    from runner.arranger_batch import MODELS, execute

    audio = tmp_path / "song.wav"
    audio.write_bytes(synthetic_wav())
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([dict(id="song01", title="Test", path=str(audio))]))
    previous = tmp_path / "previous"
    previous.mkdir()
    (previous / "ledger.json").write_text("{}")
    for model in MODELS:
        folder = previous / "attempts/song01" / model
        folder.mkdir(parents=True)
        (folder / "session.json").write_text(
            json.dumps(
                dict(
                    status="complete",
                    model=model,
                    source_sha256=arranger.digest(audio.read_bytes()),
                )
            )
        )
        (folder / "marker").write_text("preserved output")
    monkeypatch.setattr("runner.arranger_batch.load_key", lambda: None)
    monkeypatch.setattr(
        "runner.arranger_batch.api",
        lambda path: {
            "data": [
                dict(id=model, architecture={"input_modalities": ["audio"]})
                for model in MODELS.values()
            ]
        },
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("Completed work must never dispatch inference")

    monkeypatch.setattr("runner.arranger_batch.run_arrangement", forbidden)
    report = execute(tmp_path / "new", manifest, 30, resume_batch=previous)
    assert all(result["preserved"] for result in report["results"])
    assert all(
        (tmp_path / "new/attempts/song01" / model / "marker").read_text()
        == "preserved output"
        for model in MODELS
    )
