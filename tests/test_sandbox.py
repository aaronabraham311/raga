import logging
from unittest.mock import MagicMock, patch

import pytest
from modal.stream_type import StreamType

from runner.modal_sandbox import ModalSandbox
from runner.sandbox import CLIP_PATH, MAX_READ_BYTES, open_clip
from runner.sandbox_smoke import synthetic_wav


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


def test_modal_sandbox_uses_hard_limits_and_isolation():
    with (
        patch("runner.modal_sandbox.modal.App.lookup") as lookup,
        patch("runner.modal_sandbox.modal.Image.debian_slim") as image,
        patch("runner.modal_sandbox.modal.Sandbox.create") as create,
    ):
        built_image = image.return_value.uv_pip_install.return_value
        built_image.object_id = "im-test"
        create.return_value.object_id = "sb-test"
        sandbox = ModalSandbox.create()
        image.assert_called_once_with(python_version="3.15.3")
        image.return_value.uv_pip_install.assert_called_once_with(
            "numpy==2.5.5", "scipy==1.18.1"
        )
        built_image.build.assert_called_once_with(lookup.return_value)
        create.assert_called_once_with(
            "sleep",
            "infinity",
            app=lookup.return_value,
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
