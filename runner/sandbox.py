import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Protocol

CLIP_PATH = "/tmp/raga/clip.wav"
MAX_READ_BYTES = 1024 * 1024

logger = logging.getLogger(__name__)


class Sandbox(Protocol):
    @property
    def sandbox_id(self) -> str: ...

    @property
    def image_revision(self) -> str: ...

    def upload(self, path: str, data: bytes) -> None: ...

    def run(self, *command: str) -> int: ...

    def read(self, path: str, *, max_bytes: int = MAX_READ_BYTES) -> bytes: ...

    def terminate(self) -> None: ...


@contextmanager
def open_clip(create_sandbox: Callable[[], Sandbox], clip: bytes) -> Generator[Sandbox]:
    """Stage an already anonymized WAV in a fresh sandbox for one attempt."""
    sandbox = create_sandbox()
    try:
        logger.info(
            "sandbox=%s image=%s teardown=pending",
            sandbox.sandbox_id,
            sandbox.image_revision,
        )
        sandbox.upload(CLIP_PATH, clip)
        yield sandbox
    finally:
        try:
            sandbox.terminate()
        except BaseException:
            logger.error(
                "sandbox=%s image=%s teardown=failed",
                sandbox.sandbox_id,
                sandbox.image_revision,
            )
            raise
        else:
            logger.info(
                "sandbox=%s image=%s teardown=confirmed",
                sandbox.sandbox_id,
                sandbox.image_revision,
            )
