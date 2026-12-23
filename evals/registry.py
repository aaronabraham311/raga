import fcntl
import hashlib
import os
import subprocess
from pathlib import Path
from types import TracebackType
from typing import TextIO

from evals.persistence import save_private
from evals.schemas import ExperimentPlan, ExperimentRegistration, RegisteredDispatch


class ExperimentRegistry:
    def __init__(self) -> None:
        configured = os.environ.get("RAGA_EXPERIMENT_REGISTRY")
        if configured is None:
            common = (
                subprocess.check_output(
                    ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                    cwd=Path(__file__).resolve().parents[1],
                )
                .decode()
                .strip()
            )
            self.root = Path(common).parent / "runs" / ".experiments"
        else:
            self.root = Path(configured).resolve()
        self.lock: TextIO | None = None

    def __enter__(self) -> ExperimentRegistry:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = os.fdopen(
            os.open(self.root / ".lock", os.O_CREAT | os.O_RDWR, 0o600), "r+"
        )
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            raise ValueError("experiment queue is already running") from None
        self.lock = lock
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self.lock is not None:
            self.lock.close()
            self.lock = None

    def register(self, plan: ExperimentPlan, root: Path) -> None:
        if self.lock is None:
            raise ValueError("experiment registry must be locked before dispatch")
        registration = ExperimentRegistration(
            v=1,
            experiment_id=plan.experiment_id,
            execution=plan.execution,
            plan_sha256=hashlib.sha256(plan.model_dump_json().encode()).hexdigest(),
            archive=str(root.resolve()),
        )
        name = hashlib.sha256(
            f"{plan.execution}:{plan.experiment_id}".encode()
        ).hexdigest()
        path = self.root / f"{name}.json"
        try:
            save_private(path, registration.model_dump_json(indent=2))
        except FileExistsError:
            previous = ExperimentRegistration.model_validate_json(path.read_bytes())
            if previous != registration:
                raise ValueError(
                    f"experiment configuration changed or {plan.experiment_id} is already registered to {previous.archive}; resume its original plan/archive or choose an explicit new experiment_id"
                ) from None
        dispatches = self.root / "dispatches"
        for record in dispatches.glob("*.json") if dispatches.exists() else ():
            dispatch = RegisteredDispatch.model_validate_json(record.read_bytes())
            intent = Path(dispatch.archive)
            if intent.is_relative_to(root.resolve()) and (
                not intent.exists()
                or hashlib.sha256(intent.read_bytes()).hexdigest()
                != dispatch.intent_sha256
            ):
                raise ValueError(
                    "registered dispatch evidence is missing or changed; restore the archive before resuming"
                )

    def record_dispatch(self, intent: Path) -> None:
        directory = self.root / "dispatches"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        record = RegisteredDispatch(
            v=1,
            archive=str(intent.resolve()),
            intent_sha256=hashlib.sha256(intent.read_bytes()).hexdigest(),
        )
        name = hashlib.sha256(record.archive.encode()).hexdigest()
        save_private(directory / f"{name}.json", record.model_dump_json(indent=2))
