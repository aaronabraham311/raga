import json
import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from modal.exception import ExecTimeoutError
from modal.stream_type import StreamType

from runner.enums import ErrorCode, ResultStatus, TraceEventKind, TranscriptionTask
from runner.modal_sandbox import ModalSandbox
from runner.sandbox import CLIP_PATH, MAX_READ_BYTES, open_clip
from runner.schemas import FailedResult, TranscriptionError, TranscriptionJob
from runner.tracing import AttemptTrace, read_attempt
from scripts.sandbox_smoke import PROBE, PROBE_PATH, synthetic_wav


class FakeSandbox:
    sandbox_id = "fake-sandbox"
    image_revision = "fake-image"

    def __init__(self, fail_at: str = "") -> None:
        self.fail_at = fail_at
        self.files: dict[str, bytes] = {}
        self.terminated = False

    def upload(self, path: str, data: bytes) -> None:
        if self.fail_at == "upload":
            raise RuntimeError("upload failed")
        self.files[path] = data

    def run(self, *command: str) -> int:
        if self.fail_at == "run":
            raise RuntimeError("run failed")
        assert command == ("write-probe",)
        assert CLIP_PATH in self.files
        self.files["/tmp/raga/probe"] = b"result"
        return 0

    def read(self, path: str, *, max_bytes: int = MAX_READ_BYTES) -> bytes:
        data = self.files[path]
        if len(data) > max_bytes:
            raise ValueError("read limit exceeded")
        return data

    def terminate(self) -> None:
        if self.fail_at == "terminate":
            raise RuntimeError("termination failed")
        self.terminated = True
        self.files.clear()


def test_clip_attempt_stages_only_clip_and_cleans_up(caplog):
    caplog.set_level(logging.INFO)
    fake = FakeSandbox()
    clip = synthetic_wav()
    with open_clip(lambda: fake, clip) as sandbox:
        assert fake.files == {CLIP_PATH: clip}
        assert sandbox.run("write-probe") == 0
        assert sandbox.read("/tmp/raga/probe", max_bytes=6) == b"result"
    assert fake.terminated and fake.files == {}
    assert "image=fake-image teardown=confirmed" in caplog.text


@pytest.mark.parametrize("failure", ["upload", "run", "read", "body"])
def test_teardown_after_attempt_error(failure, caplog):
    caplog.set_level(logging.INFO)
    fake = FakeSandbox(fail_at=failure)
    expected_message = (
        "read limit exceeded" if failure == "read" else f"{failure} failed"
    )
    with (
        pytest.raises((RuntimeError, ValueError), match=expected_message),
        open_clip(lambda: fake, b"wav") as sandbox,
    ):
        sandbox.run("write-probe")
        if failure == "read":
            sandbox.read("/tmp/raga/probe", max_bytes=1)
        raise RuntimeError("body failed")
    assert fake.terminated
    assert "teardown=confirmed" in caplog.text


def test_failed_teardown_is_reported(caplog):
    fake = FakeSandbox(fail_at="terminate")
    with (
        pytest.raises(RuntimeError, match="termination failed"),
        open_clip(lambda: fake, b"wav"),
    ):
        pass
    assert "image=fake-image teardown=failed" in caplog.text


@pytest.mark.parametrize("include_soundfile", [False, True])
def test_modal_sandbox_uses_hard_limits_and_isolation(include_soundfile):
    with (
        patch("runner.modal_sandbox.modal.App.lookup") as lookup,
        patch("runner.modal_sandbox.modal.Image.debian_slim") as image,
        patch("runner.modal_sandbox.modal.Sandbox.create") as create,
    ):
        built_image = image.return_value.uv_pip_install.return_value
        built_image.object_id = "im-test"
        create.return_value.object_id = "sb-test"
        sandbox = ModalSandbox.create(include_soundfile=include_soundfile)
        image.assert_called_once_with(python_version="3.15.3")
        image.return_value.uv_pip_install.assert_called_once_with(
            "numpy==2.5.5",
            "scipy==1.18.1",
            *(["soundfile==0.14.0"] if include_soundfile else []),
        )
        built_image.build.assert_called_once_with(lookup.return_value)
        create.assert_called_once_with(
            "sleep",
            "infinity",
            app=lookup.return_value,
            tags=None,
            image=built_image,
            cpu=(2.0, 2.0),
            memory=(2048, 2048),
            timeout=300,
            block_network=True,
            include_oidc_identity_token=False,
            workdir="/tmp",
        )
        assert sandbox.image_revision == "im-test"
        assert sandbox.sandbox_id == "sb-test"


def test_modal_upload_command_and_teardown():
    remote = MagicMock()
    sandbox = ModalSandbox(remote, "im-test")
    sandbox.upload(CLIP_PATH, b"wav")
    remote.filesystem.write_bytes.assert_called_once_with(b"wav", CLIP_PATH)
    remote.exec.return_value.wait.return_value = 7
    assert sandbox.run("python", "script.py") == 7
    remote.exec.assert_called_once_with(
        "python",
        "script.py",
        stdout=StreamType.DEVNULL,
        stderr=StreamType.DEVNULL,
        timeout=60,
    )
    sandbox.terminate()
    remote.terminate.assert_called_once_with(wait=True)


@pytest.mark.parametrize(
    "chunks,too_large", [([b"a", b"bc"], False), ([b"abc", b"d"], True)]
)
def test_modal_read_bounds_remote_and_local(chunks, too_large):
    remote = MagicMock()
    process = remote.exec.return_value
    process.stdout = iter(chunks)
    process.wait.return_value = 0
    sandbox = ModalSandbox(remote, "im-test")
    if too_large:
        with pytest.raises(ValueError, match="exceeds 3 bytes"):
            sandbox.read("/tmp/raga/probe", max_bytes=3)
    else:
        assert sandbox.read("/tmp/raga/probe", max_bytes=3) == b"abc"
    remote.exec.assert_called_once_with(
        "/usr/bin/head",
        "-c",
        "4",
        "--",
        "/tmp/raga/probe",
        stderr=StreamType.DEVNULL,
        timeout=60,
        text=False,
    )


def test_modal_read_rejects_failed_command():
    remote = MagicMock()
    remote.exec.return_value.stdout = iter([b"partial"])
    remote.exec.return_value.wait.return_value = 1
    with pytest.raises(OSError, match="read failed"):
        ModalSandbox(remote, "im-test").read("/missing")


def test_modal_translates_command_timeouts():
    remote = MagicMock()
    remote.exec.side_effect = ExecTimeoutError("timed out")
    sandbox = ModalSandbox(remote, "im-test")
    with pytest.raises(TimeoutError, match="command timed out"):
        sandbox.run("python")
    with pytest.raises(TimeoutError, match="read timed out"):
        sandbox.read("/tmp/raga/probe")


@pytest.mark.parametrize("limit", [0, -1, MAX_READ_BYTES + 1, True, 1.5])
def test_modal_read_rejects_invalid_limit_before_execution(limit):
    remote = MagicMock()
    with pytest.raises(ValueError, match="read limit"):
        ModalSandbox(remote, "im-test").read("/tmp/raga/probe", max_bytes=limit)
    remote.exec.assert_not_called()


@pytest.mark.parametrize(
    "attack,expected_error",
    [
        ("none", None),
        ("labels", "unexpected staged files"),
        ("environment", "controller environment variable leaked"),
        ("credential-file", "credential file present"),
        ("tcp-egress", "outbound TCP connection succeeded"),
        ("udp-egress", "outbound UDP DNS received a response"),
    ],
)
def test_smoke_probe_detects_isolation_failures(tmp_path, attack, expected_error):
    workdir = tmp_path / "raga"
    workdir.mkdir()
    clip = workdir / "clip.wav"
    clip.write_bytes(synthetic_wav())
    result = workdir / "probe.json"
    sandbox_home = tmp_path / "home"
    sandbox_home.mkdir()

    sandbox_env = {}
    if attack == "labels":
        (workdir / "reference.json").write_text("private reference")
    if attack == "environment":
        sandbox_env["RAGA_SMOKE_CONTROLLER_ONLY"] = "synthetic-secret"
    if attack == "credential-file":
        (sandbox_home / ".modal.toml").write_text("synthetic-secret")

    source = PROBE.replace(repr(CLIP_PATH), repr(str(clip))).replace(
        repr(PROBE_PATH), repr(str(result))
    )
    with (
        patch("os.environ", sandbox_env),
        patch.object(Path, "home", return_value=sandbox_home),
        patch("socket.create_connection") as tcp,
        patch("socket.socket") as udp,
    ):
        if attack != "tcp-egress":
            tcp.side_effect = OSError("blocked")
        if attack != "udp-egress":
            udp.return_value.__enter__.return_value.recvfrom.side_effect = OSError(
                "blocked"
            )

        if expected_error is not None:
            with pytest.raises(RuntimeError, match=expected_error):
                exec(source, {})
            assert not result.exists()
        else:
            exec(source, {})
            assert json.loads(result.read_text())["peak_hz"] == 440


def test_sandbox_lifecycle_is_recorded_in_attempt(tmp_path):
    job = TranscriptionJob(
        v=1, id="synthetic", task=TranscriptionTask.CHORDS, duration_s=1.0
    )
    fake = FakeSandbox()
    with (
        pytest.raises(TimeoutError),
        AttemptTrace(tmp_path, "trial", job, "fake-model") as trace,
    ):
        with open_clip(lambda: fake, b"wav", trace=trace):
            raise TimeoutError("tool exceeded deadline")
    _, events, result = read_attempt(trace.path)
    assert isinstance(result, FailedResult)
    assert result.error.code == ErrorCode.TIMEOUT
    assert [event.kind for event in events] == [
        TraceEventKind.SANDBOX_CREATED,
        TraceEventKind.SANDBOX_TERMINATED,
        TraceEventKind.FINISHED,
    ]
    assert events[0].text == "sandbox=fake-sandbox image=fake-image"
    assert events[1].text == "confirmed"
    assert fake.terminated


def test_cannot_finish_before_sandbox_teardown(tmp_path):
    job = TranscriptionJob(
        v=1, id="synthetic", task=TranscriptionTask.CHORDS, duration_s=1.0
    )
    fake = FakeSandbox()
    with AttemptTrace(tmp_path, "trial", job, "fake-model") as trace:
        with open_clip(lambda: fake, b"wav", trace=trace):
            with pytest.raises(ValueError, match="terminate the sandbox"):
                trace.finish(
                    FailedResult(
                        v=1,
                        id=job.id,
                        status=ResultStatus.FAILED,
                        error=TranscriptionError(
                            code=ErrorCode.EXECUTION_ERROR, message="test"
                        ),
                    )
                )
    assert fake.terminated
    _, events, result = read_attempt(trace.path)
    assert events[-1].kind == TraceEventKind.FINISHED
    assert isinstance(result, FailedResult)
