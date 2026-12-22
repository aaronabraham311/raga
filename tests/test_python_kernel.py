import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from runner.controller import MAX_OUTPUT_BYTES, OUTPUT_PATH, _run_python
from runner.modal_sandbox import KERNEL_SOCKET, LIFETIME_SECONDS, ModalSandbox

SOURCE = Path(__file__).parents[1] / "runner"


def test_modal_kernel_is_opt_in():
    with (
        patch("runner.modal_sandbox.modal.App.lookup"),
        patch("runner.modal_sandbox.modal.Image.debian_slim"),
        patch("runner.modal_sandbox.modal.Sandbox.create") as create,
    ):
        sandbox = ModalSandbox.create(persistent_python=True)
        args, kwargs = create.call_args
        assert args[:4] == ("python", "-I", "-u", "-c")
        assert args[4] == (SOURCE / "python_kernel.py").read_text()
        assert args[5:] == (KERNEL_SOCKET, "/tmp/raga")
        assert kwargs["timeout"] == LIFETIME_SECONDS == 1800
        assert kwargs["block_network"] and not kwargs["include_oidc_identity_token"]
        remote = create.return_value
        remote.exec.return_value.wait.return_value = 0
        assert sandbox.run_cell("print(42)", OUTPUT_PATH, 8193) == 0
        command, options = remote.exec.call_args
        assert command[3] == (SOURCE / "python_cell.py").read_text()
        assert command[4:] == (KERNEL_SOCKET, "print(42)", OUTPUT_PATH, "8193")
        assert options["timeout"] == 60
        remote.exec.return_value.wait.return_value = 125
        with pytest.raises(RuntimeError, match="disconnected"):
            sandbox.run_cell("pass", OUTPUT_PATH, 8193)


def test_modal_controller_bounded_read():
    sandbox = ModalSandbox(MagicMock(), "image", persistent_python=True)
    with (
        patch.object(sandbox, "run_cell", return_value=0) as run_cell,
        patch.object(
            sandbox, "read", return_value=b"x" * (MAX_OUTPUT_BYTES + 1)
        ) as read,
    ):
        output, rc = _run_python(sandbox, "print(3)")
        assert rc == 0 and output.endswith("[output truncated]")
        run_cell.assert_called_once_with("print(3)", OUTPUT_PATH, MAX_OUTPUT_BYTES + 1)
        read.assert_called_once_with(OUTPUT_PATH, max_bytes=MAX_OUTPUT_BYTES + 1)


def test_kernel_local_protocol(tmp_path):
    # Only fixed, trusted test programs run on the host, never model code.
    kernel = (SOURCE / "python_kernel.py").read_text()
    client = (SOURCE / "python_cell.py").read_text()

    def call(code):
        completed = subprocess.run(
            [sys.executable, "-I", "-c", client, "cell.sock", code, "result", "8193"],
            cwd=tmp_path,
            timeout=10,
            check=False,
        )
        return completed.returncode, (tmp_path / "result").read_bytes()

    with subprocess.Popen(
        [sys.executable, "-I", "-u", "-c", kernel, "cell.sock", str(tmp_path)],
        cwd=tmp_path,
    ) as process:
        try:
            assert call(
                "import numpy as np\nx=np.arange(20)\ndef size(): return x.size"
            ) == (0, b"")
            assert call("print(size())") == (0, b"20\n")
            code, raw = call("1/0")
            assert code == 1 and b"ZeroDivisionError" in raw
            assert call("print('z'*1000000)") == (0, b"z" * 8193)
            assert call("print(x.sum())") == (0, b"190\n")
        finally:
            process.kill()
            process.wait(timeout=5)
