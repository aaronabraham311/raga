import socket
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from test_research_archive import archive_plan, execute

from evals.archive.enums import EvidenceKind
from evals.archive.index import materialize_program, rebuild_index
from evals.archive.store import capture_experiment, digest
from evals.experiment_plan import trial_ledger
from evals.manifest import prepare_audio
from evals.schemas import FrozenFile, TrialRequest
from evals.transcription_program import save_cell, save_program, start_program
from runner.schemas import (
    CompletedResult,
    ModelUsage,
    RunPython,
    TranscriptionObservation,
)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )


@pytest.fixture
def saved_program(pilot, tmp_path):
    plan = archive_plan(pilot)
    source = tmp_path / "source"
    execute(source, plan)
    attempt = next(source.glob("attempts/*/*"))
    trial = next(
        trial for trial in trial_ledger(plan) if trial.id == attempt.parent.name
    )
    clip = next(clip for clip in plan.clips if clip.case.id == trial.case_id)
    audio = prepare_audio(
        (Path(clip.root) / clip.case.source_path).read_bytes(), clip.case.crop
    ).wav
    request = TrialRequest(
        trial_id=trial.id,
        job=clip.job,
        audio=None,
        sandbox_audio=audio,
        prompt="fixture",
        route=plan.routes[0],
    )
    directory = attempt / "program"
    program = start_program(directory, request)
    for index in range(2):
        code = f"raise AssertionError('trusted fixture cell {index} must not run')"
        save_cell(directory, program, code)
        program.observations += (
            TranscriptionObservation(
                action=RunPython(code=code), output="fixture only", exit_code=0
            ),
        )
        program.model_usage += (
            ModelUsage(input_tokens=10, output_tokens=3, cost_usd=0),
        )
    program.elapsed_s = 2
    program.sandbox_cpu_s = 0.5
    program.result = CompletedResult.model_validate_json(
        (attempt / "result.json").read_bytes()
    )
    save_program(directory, program)
    return source, attempt, directory, program


@pytest.mark.parametrize(
    "field", ["cells", "observations", "model_usage", "result", "elapsed"]
)
def test_completed_program_cannot_shrink_or_reopen(saved_program, tmp_path, field):
    source, attempt, directory, program = saved_program
    archive = tmp_path / "archive"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    if field == "result":
        program.result = None
    elif field == "elapsed":
        program.elapsed_s = 3
    else:
        setattr(program, field, ())
    save_program(directory, program)
    capture_experiment(source, archive, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="program history"):
        rebuild_index(archive, tmp_path / "bad.sqlite")
    with pytest.raises(ValueError, match="program history"):
        materialize_program(archive, attempt.name, tmp_path / "bad-program")


@pytest.mark.parametrize(
    "field",
    ["cells", "observations", "model_usage", "route", "dependencies", "elapsed", "cpu"],
)
def test_in_progress_program_requires_fixed_identity_and_prefixes(
    saved_program, tmp_path, field
):
    source, _, directory, program = saved_program
    program.result = None
    save_program(directory, program)
    archive = tmp_path / "archive"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    if field == "cells":
        program.cells = program.cells[:1]
    elif field == "observations":
        program.observations = (
            program.observations[0].model_copy(update={"output": "rewritten"}),
            program.observations[1],
        )
    elif field == "model_usage":
        program.model_usage = (
            program.model_usage[0].model_copy(update={"input_tokens": 1}),
            program.model_usage[1],
        )
    elif field == "route":
        program.route = program.route.model_copy(update={"reasoning_effort": "changed"})
    elif field == "dependencies":
        (directory / "extra.bin").write_bytes(b"extra")
        program.dependencies += (FrozenFile(path="extra.bin", sha256=digest(b"extra")),)
    elif field == "elapsed":
        program.elapsed_s = 1
    else:
        program.sandbox_cpu_s = None
    save_program(directory, program)
    capture_experiment(source, archive, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="program history"):
        rebuild_index(archive, tmp_path / "bad.sqlite")


def test_in_progress_program_can_append_and_finalize_without_execution(
    saved_program, tmp_path
):
    source, attempt, directory, program = saved_program
    result = program.result
    program.result = None
    save_program(directory, program)
    archive = tmp_path / "archive"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    code = "raise AssertionError('third fixture cell must never execute')"
    save_cell(directory, program, code)
    program.observations += (
        TranscriptionObservation(
            action=RunPython(code=code), output="new fixture observation", exit_code=0
        ),
    )
    program.model_usage += (ModelUsage(input_tokens=12, output_tokens=4, cost_usd=0),)
    program.elapsed_s = 3
    program.sandbox_cpu_s = 0.7
    program.result = result
    save_program(directory, program)
    capture_experiment(source, archive, EvidenceKind.FRESH)
    report = rebuild_index(archive, tmp_path / "analysis.sqlite")
    assert report.snapshots == 2 and report.scored_attempts == 2
    output = tmp_path / "restored-program"
    materialized = materialize_program(archive, attempt.name, output)
    assert materialized.files == 5
    assert len(list(output.glob("cell-*.py"))) == 3
    assert (output / "cell-0003.py").read_text() == code
