from pathlib import Path

import modal
from modal.exception import TimeoutError as ModalTimeoutError
from modal.stream_type import StreamType

from runner.sandbox import MAX_READ_BYTES

SANDBOX_APP = "raga-sandboxes"
CPU_LIMIT = 2.0
MEMORY_LIMIT_MIB = 2048
LIFETIME_SECONDS = 300
COMMAND_TIMEOUT_SECONDS = 60
KERNEL_SOCKET = "/tmp/raga-python.sock"


class ModalSandbox:
    def __init__(
        self,
        sandbox: modal.Sandbox,
        image_revision: str,
        *,
        persistent_python: bool = False,
        command_timeout_seconds: int = COMMAND_TIMEOUT_SECONDS,
    ) -> None:
        self._sandbox = sandbox
        self._image_revision = image_revision
        self.persistent_python = persistent_python
        self.command_timeout_seconds = command_timeout_seconds

    @property
    def sandbox_id(self) -> str:
        return self._sandbox.object_id

    @property
    def image_revision(self) -> str:
        return self._image_revision

    @classmethod
    def create(
        cls,
        *,
        persistent_python: bool = False,
        command_timeout_seconds: int = COMMAND_TIMEOUT_SECONDS,
        memory_limit_mib: int = MEMORY_LIMIT_MIB,
        single_threaded: bool = False,
        include_soundfile: bool = False,
        lifetime_seconds: int = LIFETIME_SECONDS,
        cpu_limit: float = CPU_LIMIT,
        tags: dict[str, str] | None = None,
    ) -> ModalSandbox:
        app = modal.App.lookup(SANDBOX_APP, create_if_missing=True)
        packages = ["numpy==2.5.5", "scipy==1.18.1"]
        if include_soundfile:
            packages.append("soundfile==0.14.0")
        image = modal.Image.debian_slim(python_version="3.15.3").uv_pip_install(
            *packages
        )
        image.build(app)
        revision = image.object_id
        entrypoint = ["sleep", "infinity"]
        if persistent_python:
            driver = Path(__file__).with_name("python_kernel.py").read_text()
            entrypoint = [
                "python",
                "-I",
                "-u",
                "-c",
                driver,
                KERNEL_SOCKET,
                "/tmp/raga",
            ]
        numerical_environment: dict = (
            {
                "env": {
                    "OPENBLAS_NUM_THREADS": "1",
                    "VECLIB_MAXIMUM_THREADS": "1",
                    "OMP_NUM_THREADS": "1",
                }
            }
            if single_threaded
            else {}
        )
        sandbox = modal.Sandbox.create(
            *entrypoint,
            app=app,
            tags=tags,
            image=image,
            cpu=(cpu_limit, cpu_limit),
            memory=(memory_limit_mib, memory_limit_mib),
            timeout=lifetime_seconds,
            block_network=True,
            include_oidc_identity_token=False,
            workdir="/tmp",
            **numerical_environment,
        )
        return cls(
            sandbox,
            revision,
            persistent_python=persistent_python,
            command_timeout_seconds=command_timeout_seconds,
        )

    def run_cell(self, code: str, output: str, limit: int) -> int:
        if not self.persistent_python:
            raise RuntimeError("No persistent Python session")
        client = Path(__file__).with_name("python_cell.py").read_text()
        status = self.run(
            "python", "-I", "-c", client, KERNEL_SOCKET, code, output, str(limit)
        )
        if status not in (0, 1):
            raise RuntimeError("Persistent Python worker disconnected")
        return status

    def upload(self, path: str, data: bytes) -> None:
        self._sandbox.filesystem.write_bytes(data, path)

    def run(self, *command: str) -> int:
        # Commands write artifacts for bounded retrieval. Discard unbounded logs.
        try:
            process = self._sandbox.exec(
                *command,
                stdout=StreamType.DEVNULL,
                stderr=StreamType.DEVNULL,
                timeout=self.command_timeout_seconds,
            )
            return process.wait()
        except ModalTimeoutError as exc:
            raise TimeoutError("sandbox command timed out") from exc

    def read(self, path: str, *, max_bytes: int = MAX_READ_BYTES) -> bytes:
        if type(max_bytes) is not int or not 0 < max_bytes <= MAX_READ_BYTES:
            raise ValueError(f"read limit must be between 1 and {MAX_READ_BYTES} bytes")

        # Bound the remote read and independently cap the bytes buffered locally.
        try:
            process = self._sandbox.exec(
                "/usr/bin/head",
                "-c",
                str(max_bytes + 1),
                "--",
                path,
                stderr=StreamType.DEVNULL,
                timeout=self.command_timeout_seconds,
                text=False,
            )
            data = bytearray()
            for chunk in process.stdout:
                if len(data) + len(chunk) > max_bytes:
                    raise ValueError(f"sandbox file exceeds {max_bytes} bytes")
                data.extend(chunk)
            if process.wait() != 0:
                raise OSError("sandbox file read failed")
            return bytes(data)
        except ModalTimeoutError as exc:
            raise TimeoutError("sandbox read timed out") from exc

    def terminate(self) -> None:
        self._sandbox.terminate(wait=True)
