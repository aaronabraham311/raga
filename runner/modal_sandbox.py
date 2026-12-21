import modal
from modal.exception import TimeoutError as ModalTimeoutError
from modal.stream_type import StreamType

from runner.sandbox import MAX_READ_BYTES

CPU_LIMIT = 2.0
MEMORY_LIMIT_MIB = 2048
LIFETIME_SECONDS = 300
COMMAND_TIMEOUT_SECONDS = 60


class ModalSandbox:
    def __init__(self, sandbox: modal.Sandbox, image_revision: str) -> None:
        self._sandbox = sandbox
        self._image_revision = image_revision

    @property
    def sandbox_id(self) -> str:
        return self._sandbox.object_id

    @property
    def image_revision(self) -> str:
        return self._image_revision

    @classmethod
    def create(cls) -> ModalSandbox:
        app = modal.App.lookup("raga-sandboxes", create_if_missing=True)
        image = modal.Image.debian_slim(python_version="3.15.3").uv_pip_install(
            "numpy==2.5.5", "scipy==1.18.1"
        )
        image.build(app)
        revision = image.object_id
        sandbox = modal.Sandbox.create(
            "sleep",
            "infinity",
            app=app,
            image=image,
            cpu=(CPU_LIMIT, CPU_LIMIT),
            memory=(MEMORY_LIMIT_MIB, MEMORY_LIMIT_MIB),
            timeout=LIFETIME_SECONDS,
            block_network=True,
            include_oidc_identity_token=False,
            workdir="/tmp",
        )
        return cls(sandbox, revision)

    def upload(self, path: str, data: bytes) -> None:
        self._sandbox.filesystem.write_bytes(data, path)

    def run(self, *command: str) -> int:
        # Commands write artifacts for bounded retrieval. Discard unbounded logs.
        try:
            process = self._sandbox.exec(
                *command,
                stdout=StreamType.DEVNULL,
                stderr=StreamType.DEVNULL,
                timeout=COMMAND_TIMEOUT_SECONDS,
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
                timeout=COMMAND_TIMEOUT_SECONDS,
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
