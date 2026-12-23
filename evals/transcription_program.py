import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, runtime_checkable

from evals.persistence import replace_private, save_bytes, save_private
from evals.schemas import FrozenFile, TranscriptionProgram, TrialRequest
from runner.controller import MAX_OUTPUT_BYTES, OUTPUT_PATH, PREDICTION_PATH
from runner.modal_sandbox import ModalSandbox
from runner.parsers import parse_prediction
from runner.sandbox import MAX_READ_BYTES, Sandbox, open_clip
from runner.schemas import CompletedResult, RunPython
from runner.tracing import redact


@runtime_checkable
class PersistentPython(Protocol):
    def run_cell(self, code: str, output: str, limit: int) -> int: ...


def run_cell(sandbox: Sandbox, code: str) -> tuple[str, int]:
    if not isinstance(sandbox, PersistentPython):
        raise RuntimeError("autonomous mode requires persistent Python")
    status = sandbox.run_cell(code, OUTPUT_PATH, MAX_OUTPUT_BYTES + 1)
    raw = sandbox.read(OUTPUT_PATH, max_bytes=MAX_OUTPUT_BYTES + 1)
    output = raw[:MAX_OUTPUT_BYTES].decode(errors="replace")
    if len(raw) > MAX_OUTPUT_BYTES:
        output += "\n[output truncated]"
    return redact(output), status


def start_program(path: Path, request: TrialRequest) -> TranscriptionProgram:
    assert request.sandbox_audio is not None
    path.mkdir(mode=0o700)
    save_bytes(path / "clip.wav", request.sandbox_audio)
    program = TranscriptionProgram(
        v=1,
        trial_id=request.trial_id,
        job=request.job,
        route=request.route,
        include_soundfile=True,
        dependencies=(
            FrozenFile(
                path="clip.wav",
                sha256=hashlib.sha256(request.sandbox_audio).hexdigest(),
            ),
        ),
    )
    save_program(path, program)
    return program


def save_program(path: Path, program: TranscriptionProgram) -> None:
    replace_private(path / "program.json", program.model_dump_json(indent=2))


def save_cell(path: Path, program: TranscriptionProgram, code: str) -> None:
    name = f"cell-{len(program.cells) + 1:04}.py"
    save_private(path / name, code)
    program.cells += (
        FrozenFile(path=name, sha256=hashlib.sha256(code.encode()).hexdigest()),
    )
    save_program(path, program)


def replay_program(
    path: Path, *, create_sandbox: Callable[[], Sandbox] | None = None
) -> CompletedResult:
    program = TranscriptionProgram.model_validate_json(
        (path / "program.json").read_bytes()
    )
    if not isinstance(program.result, CompletedResult):
        raise ValueError("program has no completed prediction")
    if tuple(item.path for item in program.dependencies) != ("clip.wav",):
        raise ValueError("unexpected program dependencies")
    for index, item in enumerate(program.cells, 1):
        if item.path != f"cell-{index:04}.py":
            raise ValueError("invalid cell order")
    for item in (*program.dependencies, *program.cells):
        if hashlib.sha256((path / item.path).read_bytes()).hexdigest() != item.sha256:
            raise ValueError("program dependency changed")
    cells = [
        observation
        for observation in program.observations
        if isinstance(observation.action, RunPython)
    ]
    if len(cells) != len(program.cells):
        raise ValueError("program contains an unfinished cell")
    for cell, item in zip(cells, program.cells, strict=True):
        assert isinstance(cell.action, RunPython)
        if cell.action.code != (path / item.path).read_text():
            raise ValueError("cell differs from its observation")
    if create_sandbox is None and not program.route.permit_sandbox_transfer:
        raise ValueError("sandbox audio transfer is not permitted")
    factory = create_sandbox or (
        lambda: ModalSandbox.create(
            persistent_python=True,
            include_soundfile=program.include_soundfile,
            lifetime_seconds=max(1, int(program.route.wall_time_s)),
            command_timeout_seconds=min(60, max(1, int(program.route.wall_time_s))),
        )
    )
    with open_clip(factory, (path / "clip.wav").read_bytes()) as sandbox:
        for cell in cells:
            assert isinstance(cell.action, RunPython)
            _, status = run_cell(sandbox, cell.action.code)
            if status != cell.exit_code:
                raise ValueError("replayed cell status changed")
        prediction = parse_prediction(
            program.job, sandbox.read(PREDICTION_PATH, max_bytes=MAX_READ_BYTES)
        )
        if prediction != program.result.prediction:
            raise ValueError("replayed prediction changed")
    return program.result
