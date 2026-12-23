import json
import logging
import re
import threading
from collections.abc import Callable
from pathlib import Path
from queue import Empty, Full, Queue

from runner.arrangement.schemas import ActionObservation, ProgressMessage
from runner.enums import NarrationTopic
from runner.tracing import redact

PROMPT = Path(__file__).with_suffix(".txt").read_text()
LOGGER = logging.getLogger(__name__)


def bounded(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit * 2 // 3] + "\n[...omitted...]\n" + text[-limit // 3 :]


def topic(message: str) -> NarrationTopic | None:
    patterns = (
        (NarrationTopic.DIAGNOSTICS, r"diagnos|renderer|string numbering"),
        (NarrationTopic.SUBMISSION, r"submitt"),
        (NarrationTopic.DRAFT, r"compos|revising|rebuilt|rendering"),
        (NarrationTopic.REASSESSMENT, r"limited.{0,20}chord|bias|assumption"),
        (NarrationTopic.PITCH_REFERENCE, r"pitch reference|tuning"),
        (
            NarrationTopic.STRUCTURE,
            r"identify.{0,20}repeat|recurring.{0,15}patterns.*sections",
        ),
        (NarrationTopic.HARMONY, r"bass.*(?:harmony|chord)"),
        (
            NarrationTopic.TIMING,
            r"bar.phase|bar alignment|beat alignment|pulse|attack timing",
        ),
        (NarrationTopic.DYNAMICS, r"dynamics|entry.*exit|opening.*ending"),
    )
    return next(
        (name for name, pattern in patterns if re.search(pattern, message, re.I)), None
    )


class Narrator:
    def __init__(
        self,
        request: Callable[[str, bytes | None, int], tuple[str, str]],
        publish: Callable[[ProgressMessage], None],
        cancelled: Callable[[], bool],
        stopped: threading.Event | None = None,
    ) -> None:
        self.request, self.publish, self.cancelled = request, publish, cancelled
        self.queue: Queue[ActionObservation] = Queue(maxsize=32)
        self.stopped = stopped or threading.Event()
        self.lock = threading.Lock()
        self.messages: list[str] = []
        self.previous = ""
        self.previous_failed = False
        self.seen: set[NarrationTopic] = set()
        self.thread = threading.Thread(
            target=self._run, name="raga-narration", daemon=True
        )
        self.thread.start()

    def _emit(self, message: ProgressMessage, *, model_update: bool = False) -> None:
        with self.lock:
            if model_update and self.stopped.is_set():
                return
            try:
                self.publish(message)
            except Exception as exc:
                LOGGER.warning("Could not save narration: %s", type(exc).__name__)
                self.stopped.set()

    def submit(self, action: ActionObservation) -> None:
        try:
            if self.cancelled():
                return
            if action.error or action.submitted:
                self._emit(
                    ProgressMessage(
                        turn=action.turn,
                        text="An arrangement step failed to run."
                        if action.error
                        else "Guitar part submitted for final checks.",
                        error=bool(action.error),
                    )
                )
            if self.stopped.is_set():
                return
            observation = action.model_copy(
                update={
                    "code": bounded(redact(action.code, truncate=False), 10000),
                    "output": bounded(redact(action.output, truncate=False), 1800),
                    "error": redact(action.error)[:700],
                }
            )
            self.queue.put_nowait(observation)
        except Full:
            pass
        except Exception as exc:
            LOGGER.warning("Could not queue narration: %s", type(exc).__name__)
            self.stopped.set()

    def _run(self) -> None:
        while not self.stopped.is_set():
            try:
                action = self.queue.get(timeout=0.1)
            except Empty:
                continue
            try:
                if self.stopped.is_set() or self.cancelled():
                    return
                evidence = json.dumps(
                    dict(
                        prior_programs=self.previous,
                        recent_messages=self.messages[-8:],
                        current_completed_action=action.model_dump(mode="json"),
                    ),
                    ensure_ascii=False,
                )
                reply, _ = self.request(PROMPT + "\n\n" + evidence, None, 100)
                if self.stopped.is_set() or self.cancelled():
                    return
                text = " ".join(reply.split())
                if (
                    not text
                    or text == "SKIP"
                    or len(text) > 300
                    or len(text.split()) > 32
                ):
                    continue
                required = bool(
                    action.error or action.submitted or self.previous_failed
                )
                category = topic(text)
                if redact(text) != text:
                    continue
                if not required and (
                    text in self.messages[-4:]
                    or category is not None
                    and category in self.seen
                    and category != NarrationTopic.DRAFT
                ):
                    continue
                if action.playback is None and re.search(
                    r"\blistening\b|\bauditioning\b|\bpreview (?:is )?ready\b",
                    text,
                    re.I,
                ):
                    continue
                self._emit(
                    ProgressMessage(
                        turn=action.turn, text=text, error=bool(action.error)
                    ),
                    model_update=True,
                )
                self.messages.append(text)
                if category is not None:
                    self.seen.add(category)
                del self.messages[:-8]
            except Exception as exc:
                LOGGER.warning("Progress narration stopped: %s", type(exc).__name__)
                self.stopped.set()
            finally:
                self.previous = (self.previous + "\n\n" + action.code)[-4000:]
                self.previous_failed = bool(action.error)
                self.queue.task_done()

    def close(self) -> None:
        with self.lock:
            self.stopped.set()
        self.thread.join(timeout=9)
