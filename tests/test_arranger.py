import json
from unittest.mock import patch

import pytest

from runner import arranger
from runner.arrangement.model import Budget, api
from runner.arrangement.prompts import MAX_HISTORY_BYTES, _history_text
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


def test_feedback_preserves_slash_chords_and_anonymous_filenames():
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


def test_history_keeps_complete_findings_beyond_four_turns(tmp_path):
    history = [
        dict(turn=i, code=f"print('analysis {i}')", output=f"finding {i}\n" * 200)
        for i in range(7)
    ]
    text, _ = arranger.prompt(291, history, tmp_path)
    assert text.count("finding 0\n") == 200
    assert text.index("analysis 0") < text.index("analysis 6")
    assert "abbreviated" not in text and "History shortened" not in text


def test_history_drops_old_complete_turns_only_at_byte_limit(tmp_path):
    history = [
        dict(turn=i, code=f"print('analysis {i}')", output=f"finding {i}\n" * 1600)
        for i in range(5)
    ]
    text = _history_text(history)
    assert len(text.encode()) <= MAX_HISTORY_BYTES
    assert "History shortened" in text
    assert "Turn 0 code:" not in text and "Turn 4 code:" in text
    assert text.count("finding 4\n") == 1600
    assert text.count("finding 3\n") == 1600


def test_oversized_latest_turn_preserves_unicode_and_reports_omission():
    text = _history_text([dict(turn=0, code="pass", output="界" * 30000 + "ENDING")])
    assert len(text.encode()) <= MAX_HISTORY_BYTES
    assert "Middle of this turn omitted" in text
    assert text.endswith("ENDING") and "\ufffd" not in text


def test_incomplete_response_preserves_only_pending_verified_playback(tmp_path):
    audio = synthetic_wav()
    (tmp_path / "0.wav").write_bytes(audio)
    history = [dict(turn=0, packet=arranger.digest(audio), play=["song.wav", 0, 1])]
    history.extend(dict(turn=i, response_incomplete=True) for i in (1, 2))
    text, packet = arranger.prompt(291, history, tmp_path)
    assert packet == audio and "['song.wav', 0, 1]" in text
    (tmp_path / "0.wav").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Playback changed|Listening packet changed"):
        arranger.prompt(291, history, tmp_path)
    (tmp_path / "0.wav").write_bytes(audio)
    history.append(
        dict(turn=3, code="raise ValueError()", exit=1, error="Python error")
    )
    assert arranger.prompt(291, history, tmp_path)[1] is None


def test_new_playback_replaces_pending_audio_and_incomplete_does_not_invent_audio(
    tmp_path,
):
    history = [dict(turn=0, response_incomplete=True)]
    assert arranger.prompt(291, history, tmp_path)[1] is None
    audio = synthetic_wav()
    (tmp_path / "1.wav").write_bytes(audio)
    history.append(
        dict(turn=1, packet=arranger.digest(audio), play=["preview.wav", 2, 1])
    )
    history.append(dict(turn=2, response_incomplete=True))
    text, packet = arranger.prompt(291, history, tmp_path)
    assert packet == audio
    assert "Attached audio is your requested playback ['preview.wav', 2, 1]" in text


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
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
        capo=0,
        guide="Test",
        events=[[i * 0.09, 1, 0, 0.05, 0.5] for i in range(10)],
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

    steps = []
    result = arranger.run_arrangement(
        synthetic_wav(),
        "test",
        tmp_path / "attempt",
        request,
        create_sandbox=lambda: sandbox,
        progress=steps.append,
    )
    assert [(step.stage, step.turn) for step in steps] == [
        ("preparing", None),
        ("arranging", 1),
        ("executing", 1),
        ("arranging", 2),
        ("executing", 2),
        ("extracting", 2),
        ("listening", 3),
        ("executing", 3),
        ("rendering", 3),
        ("saving", None),
    ]
    assert steps[6].clip_seconds == arranger.audio_duration(calls[2][1])
    assert result["status"] == "complete" and sandbox.terminated
    assert (
        calls[0][1] is None and calls[1][1] is None and calls[2][1].startswith(b"RIFF")
    )
    assert all(call[2] == 16384 for call in calls)
    assert "NameError" in calls[1][0]
    assert (tmp_path / "attempt/result/guitar.wav").is_file()
    with pytest.raises(ValueError, match="fresh attempt"):
        arranger.run_arrangement(synthetic_wav(), "test", tmp_path / "attempt", request)


def test_missing_fingers_are_returned_to_model_for_correction(tmp_path, monkeypatch):
    from runner.arrangement.performance import load_result

    sandbox = Sandbox()
    folder = tmp_path / "attempt"
    calls = []
    chord: dict[str, object] = dict(
        start=0, end=1, chord="B7/D#", frets=[-1, -1, 1, 2, 0, 2]
    )
    document = dict(
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
        capo=0,
        guide="Synthetic",
        events=[[0, 4, 1, 0.2, 0.5]],
        chords=[chord],
    )

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            return 0, "", {"submit": "part.json"}

        def artifact(self, path):
            return json.dumps(document).encode()

    def request(text, audio, limit):
        assert not (folder / "result").exists()
        assert "Fingers are REQUIRED whenever frets are supplied" in text
        calls.append(text)
        if len(calls) == 2:
            assert "chords[0]: Supply fingers for the saved frets" in text
            chord["fingers"] = [0, 0, 1, 2, 0, 3]
        return "pass", "fixture"

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    status = arranger.run_arrangement(
        synthetic_wav(), "test", folder, request, create_sandbox=lambda: sandbox
    )
    assert status["status"] == "complete" and len(calls) == 2
    history = json.loads((folder / "history.json").read_text())
    assert "submitted" not in history[0] and history[1]["submitted"] == "part.json"
    assert load_result(folder / "result").score.chords[0].fingers == [0, 0, 1, 2, 0, 3]
    assert sandbox.terminated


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
    budget.reserve("earlier-request", 0.5)
    budget.settle("earlier-request", 0.5)
    budget.reserve("one", 1)
    with pytest.raises(RuntimeError, match="Unknown billing"):
        budget.reserve("two", 1)
    budget.settle("one", 1)
    with pytest.raises(RuntimeError, match="insufficient"):
        budget.reserve("two", 1)
    budget.settle("one", None)
    with pytest.raises(RuntimeError, match="Unknown billing"):
        budget.reserve("two", 0.1)
    budget.settle("one", 0.2)
    budget.reserve("two", 1)
    with pytest.raises(ValueError, match="already dispatched"):
        budget.reserve("two", 0.1)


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


@pytest.mark.parametrize(
    "events",
    [
        [[0, 1, 0, 0.2, 0.5]],
        [[i * 0.01, 1, 0, 0.005, 0.5] for i in range(10)],
    ],
    ids=["one-note-part", "part-with-trailing-silence"],
)
def test_valid_event_submission_has_no_note_count_or_coverage_threshold(
    tmp_path, monkeypatch, events
):
    sandbox = Sandbox()
    calls = []

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            return 0, "", {"submit": "part.json"}

        def artifact(self, path):
            return json.dumps(
                dict(
                    measures=[dict(start=0, end=1, numerator=4, denominator=4)],
                    capo=0,
                    guide="Synthetic",
                    events=events,
                )
            ).encode()

    def request(*args):
        calls.append(args)
        return "pass", "synthetic"

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    folder = tmp_path / "attempt"
    result = arranger.run_arrangement(
        synthetic_wav(), "test", folder, request, create_sandbox=lambda: sandbox
    )
    assert result["status"] == "complete" and result["actions"] == len(calls) == 1
    assert sandbox.terminated and (folder / "result/guitar.wav").is_file()
    part = json.loads((folder / "result/part.json").read_text())
    assert part["events"] == events


def test_recovery_replays_current_feedback_and_preserves_original_records(
    tmp_path, monkeypatch
):
    audio = synthetic_wav()
    previous = tmp_path / "previous"
    prior_code = "# Prior analysis\nprint('F#/A/C#')"
    output = "F#/A/C#\n/Users/example/private.txt"
    arranger.save(
        previous / "session.json",
        dict(model="test", source_sha256=arranger.digest(audio)),
    )
    arranger.save(
        previous / "history.json",
        [dict(turn=0, code=prior_code, exit=0, output=arranger.clean(output))],
    )
    original = {p.name: p.read_bytes() for p in previous.iterdir()}
    sandbox = Sandbox()
    executed = []
    calls = []

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            executed.append(code)
            if code == prior_code:
                return 0, output, None
            return 0, "", {"submit": "part.json"}

        def artifact(self, path):
            return json.dumps(
                dict(
                    measures=[dict(start=0, end=1, numerator=4, denominator=4)],
                    capo=0,
                    guide="Synthetic",
                    events=[[0, 1, 0, 0.2, 0.5]],
                )
            ).encode()

    def request(text, packet, tokens):
        calls.append(text)
        assert executed == [prior_code]
        assert "F#/A/C#" in text and "/Users/example" not in text
        return "pass", "synthetic"

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    folder = tmp_path / "recovered"
    result = arranger.run_arrangement(
        audio,
        "test",
        folder,
        request,
        create_sandbox=lambda: sandbox,
        resume_from=previous,
    )
    assert result["status"] == "complete" and result["recovered_actions"] == 1
    assert executed == [prior_code, "pass"] and len(calls) == 1
    assert original == {p.name: p.read_bytes() for p in previous.iterdir()}
    assert "feedback_filter" not in result
    history = json.loads((folder / "history.json").read_text())
    assert all("feedback_filter" not in row for row in history)
    assert sandbox.terminated


def test_failed_publication_does_not_end_model_session(tmp_path, monkeypatch):
    from pathlib import Path

    from runner.arrangement.performance import load_result

    sandbox = Sandbox()
    folder = tmp_path / "attempt"
    calls = []
    document = dict(
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
        capo=0,
        guide="Test",
        events=[[0, 1, 0, 0.2, 0.5]],
    )

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            return 0, "", {"submit": "part.json"}

        def artifact(self, path):
            return json.dumps(document).encode()

    original_write = Path.write_text
    failures = 0

    def fail_once(path, *args, **kwargs):
        nonlocal failures
        if path.name == "part.json" and failures == 0:
            failures += 1
            raise OSError("injected manifest write failure")
        return original_write(path, *args, **kwargs)

    def request(text, audio, limit):
        assert not (folder / "result").exists()
        calls.append(text)
        return "pass", "fixture"

    monkeypatch.setattr(Path, "write_text", fail_once)
    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    status = arranger.run_arrangement(
        synthetic_wav(), "test", folder, request, create_sandbox=lambda: sandbox
    )
    assert failures == 1 and len(calls) == 2
    assert "injected manifest write failure" in calls[1]
    assert status["status"] == "complete" and status["result_dir"] == "result"
    history = json.loads((folder / "history.json").read_text())
    assert "submitted" not in history[0] and history[1]["submitted"] == "part.json"
    assert load_result(folder / status["result_dir"]).score.guide == "Test"
    assert sandbox.terminated


@pytest.mark.parametrize("failure_at", ["upload", "request", "cell"])
@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_cancelled_session_retains_records_and_cleanup_status(
    tmp_path, monkeypatch, failure_at, cleanup_fails
):
    class InterruptibleSandbox(Sandbox):
        def upload(self, path, data):
            if failure_at == "upload":
                raise KeyboardInterrupt()
            super().upload(path, data)

        def terminate(self):
            if cleanup_fails:
                raise RuntimeError("termination failed")
            super().terminate()

    sandbox = InterruptibleSandbox()
    calls = []

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            assert code == "pass" and failure_at == "cell"
            raise KeyboardInterrupt()

    def request(*args):
        calls.append(args)
        if failure_at == "request":
            raise KeyboardInterrupt()
        return "pass", "paid-receipt"

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    folder = tmp_path / "attempt"
    with pytest.raises(KeyboardInterrupt):
        arranger.run_arrangement(
            synthetic_wav(), "test", folder, request, create_sandbox=lambda: sandbox
        )
    session = json.loads((folder / "session.json").read_text())
    lifecycle = json.loads((folder / "lifecycle.json").read_text())
    history = json.loads((folder / "history.json").read_text())
    assert session["status"] == "cancelled" and session["sandbox"] == "synthetic"
    assert session["sandbox_cleanup_confirmed"] is not cleanup_fails
    assert sandbox.terminated is not cleanup_fails
    assert lifecycle[-2] == {
        "kind": "sandbox_terminated",
        "confirmed": not cleanup_fails,
    }
    assert lifecycle[-1]["kind"] == "attempt_cancelled"
    assert len(calls) == (0 if failure_at == "upload" else 1)
    assert not (folder / "result").exists()
    if failure_at == "cell":
        assert session["actions"] == 1
        assert history[0]["interrupted"] and history[0]["receipt"] == "paid-receipt"
        assert history[0]["code"] == "pass"
        with pytest.raises(ValueError, match="Cannot replay an interrupted cell"):
            arranger.run_arrangement(
                synthetic_wav(),
                "test",
                tmp_path / "new",
                request,
                resume_from=folder,
                create_sandbox=lambda: sandbox,
            )
    else:
        assert history == []


def test_worker_failure_preserves_attempted_program(tmp_path, monkeypatch):
    sandbox = Sandbox()
    calls = []

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            raise RuntimeError("Persistent Python worker disconnected")

    def request(*args):
        calls.append(args)
        return "pass", "paid-receipt"

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    folder = tmp_path / "attempt"
    with pytest.raises(RuntimeError, match="worker disconnected"):
        arranger.run_arrangement(
            synthetic_wav(), "test", folder, request, create_sandbox=lambda: sandbox
        )
    session = json.loads((folder / "session.json").read_text())
    history = json.loads((folder / "history.json").read_text())
    assert session["status"] == "failed" and session["sandbox_cleanup_confirmed"]
    assert sandbox.terminated and len(calls) == 1
    assert history[0]["receipt"] == "paid-receipt" and history[0]["code"] == "pass"
    assert history[0]["interrupted"] and "worker disconnected" in history[0]["error"]


def test_published_result_survives_cleanup_failure(tmp_path, monkeypatch):
    from runner.arrangement.performance import load_result

    class FailingSandbox(Sandbox):
        def terminate(self):
            raise RuntimeError("termination failed")

    sandbox = FailingSandbox()

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            return 0, "", {"submit": "part.json"}

        def artifact(self, path):
            return json.dumps(
                dict(
                    measures=[dict(start=0, end=1, numerator=4, denominator=4)],
                    capo=0,
                    guide="Synthetic",
                    events=[[0, 1, 0, 0.2, 0.5]],
                )
            ).encode()

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    folder = tmp_path / "attempt"
    with pytest.raises(RuntimeError, match="termination failed"):
        arranger.run_arrangement(
            synthetic_wav(),
            "test",
            folder,
            lambda *args: ("pass", "paid-receipt"),
            create_sandbox=lambda: sandbox,
        )
    session = json.loads((folder / "session.json").read_text())
    assert session["status"] == "failed"
    assert session["sandbox_cleanup_confirmed"] is False
    assert session["result_dir"] == "result"
    assert load_result(folder / "result").score.guide == "Synthetic"
