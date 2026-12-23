import logging
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Protocol

from runner.enums import TraceEventKind
from runner.tracing import AttemptTrace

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
def open_clip(
    create_sandbox: Callable[[], Sandbox],
    clip: bytes,
    *,
    trace: AttemptTrace | None = None,
    on_created: Callable[[Sandbox], None] | None = None,
    on_terminated: Callable[[bool], None] | None = None,
) -> Generator[Sandbox]:
    """Stage an already anonymized WAV in a fresh sandbox for one attempt."""
    sandbox = create_sandbox()
    try:
        logger.info(
            "sandbox=%s image=%s teardown=pending",
            sandbox.sandbox_id,
            sandbox.image_revision,
        )
        if trace is not None:
            trace.record(
                TraceEventKind.SANDBOX_CREATED,
                text=f"sandbox={sandbox.sandbox_id} image={sandbox.image_revision}",
            )
        if on_created is not None:
            on_created(sandbox)
        sandbox.upload(CLIP_PATH, clip)
        yield sandbox
    finally:
        body_error = sys.exception()
        status = "failed"
        try:
            sandbox.terminate()
        except BaseException:
            logger.error(
                "sandbox=%s image=%s teardown=failed",
                sandbox.sandbox_id,
                sandbox.image_revision,
            )
            if body_error is None:
                raise
        else:
            status = "confirmed"
            logger.info(
                "sandbox=%s image=%s teardown=confirmed",
                sandbox.sandbox_id,
                sandbox.image_revision,
            )
        finally:
            if on_terminated is not None:
                on_terminated(status == "confirmed")
            if trace is not None:
                try:
                    trace.record(TraceEventKind.SANDBOX_TERMINATED, text=status)
                except Exception:
                    if body_error is None and status == "confirmed":
                        raise
                    logger.error("could not record sandbox teardown")
