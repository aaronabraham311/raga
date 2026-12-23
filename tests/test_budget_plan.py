import json
import socket
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evals import budget_plan
from evals.budget_plan import build_budget_plans
from evals.enums import InferenceBudgetLevel
from evals.experiment import run_experiment
from evals.experiment_plan import trial_ledger, validate_experiment
from evals.parsers import parse_experiment_plan
from evals.schemas import ExperimentQueue
from runner.enums import TranscriptionTask


@pytest.fixture
def budget_config(pilot, tmp_path, monkeypatch):
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )
    _, _, dataset = pilot
    path = tmp_path / "budgets.json"
    path.write_text(
        json.dumps(
            {
                "v": 1,
                "experiment_id": "budget-fixture",
                "protocol": "budget-development-v1",
                "stage": "development",
                "execution": "offline_mock",
                "datasets": [
                    {
                        "dataset": "AAM",
                        "root": str(dataset),
                        "split": "development",
                        "recording_ids": ["0004", "0005"],
                    }
                ],
                "conditions": [
                    {
                        "condition": "direct",
                        "text": "Transcribe the clip.",
                        "mode": "direct_multiturn",
                    },
                    {
                        "condition": "python",
                        "text": "Transcribe the clip.",
                        "mode": "autonomous",
                    },
                ],
                "routes": [
                    {
                        "model": "mock-model",
                        "provider": "mock-provider",
                        "reasoning_effort": "low",
                    }
                ],
                "repeats": [1, 2],
            }
        )
    )
    return path


def test_frozen_budgets_preview_same_audio_and_distinct_ids(budget_config, tmp_path):
    plans = build_budget_plans(budget_config, task=TranscriptionTask.CHORDS)
    assert plans == build_budget_plans(budget_config, task=TranscriptionTask.CHORDS)
    assert [
        (
            p.routes[0].max_output_tokens,
            p.routes[0].wall_time_s,
            p.routes[0].max_turns,
            p.routes[0].max_tool_calls,
        )
        for p in plans
    ] == [(4000, 75, 4, 4), (8000, 150, 8, 8), (16000, 300, 16, 16)]
    assert {p.experiment_id for p in plans} == {
        f"budget-fixture-chords-{level}" for level in InferenceBudgetLevel
    }
    trials = [trial for plan in plans for trial in trial_ledger(plan)]
    assert len(trials) == len({trial.id for trial in trials}) == 24
    assert {trial.condition for trial in trials} == {"direct", "python"}
    assert {trial.repeat for trial in trials} == {1, 2}
    assert all(plan.clips == plans[0].clips for plan in plans)
    for plan in plans:
        route = plan.routes[0]
        assert (route.model, route.provider, route.reasoning_effort) == (
            "mock-model",
            "mock-provider",
            "low",
        )
        assert not route.permit_audio_transfer and not route.permit_sandbox_transfer
        report = run_experiment(tmp_path / plan.experiment_id, plan)
        assert report.dispatched == report.complete == 0


def test_low_high_subset_retains_ids(budget_config):
    all_plans = build_budget_plans(budget_config, task=TranscriptionTask.CHORDS)
    subset = build_budget_plans(
        budget_config,
        task=TranscriptionTask.CHORDS,
        levels=(InferenceBudgetLevel.LOW, InferenceBudgetLevel.HIGH),
    )
    assert subset == (all_plans[0], all_plans[2])


@pytest.mark.parametrize(
    "levels", [(), (InferenceBudgetLevel.LOW, InferenceBudgetLevel.LOW)]
)
def test_reject_empty_or_duplicate_budgets(budget_config, levels):
    with pytest.raises(ValueError, match="distinct"):
        build_budget_plans(budget_config, task=TranscriptionTask.CHORDS, levels=levels)


@pytest.mark.parametrize("change", ["task", "mute", "no_audio", "duplicate_route"])
def test_invalid_comparison_rejected(budget_config, change):
    config = json.loads(budget_config.read_text())
    task = TranscriptionTask.CHORDS
    if change == "task":
        task = TranscriptionTask.MELODY
    elif change == "mute":
        config["conditions"][0]["mute_audio"] = True
    elif change == "no_audio":
        config["conditions"][1]["include_audio"] = False
    else:
        config["routes"] *= 2
    budget_config.write_text(json.dumps(config))
    with pytest.raises(ValueError):
        build_budget_plans(budget_config, task=task)


def test_audio_change_between_budgets_rejected(budget_config, monkeypatch):
    original = budget_plan.build_experiment_plan
    calls = 0

    def changed(*args, **kwargs):
        nonlocal calls
        plan = original(*args, **kwargs)
        calls += 1
        if calls == 2:
            clip = plan.clips[0].model_copy(update={"wav_sha256": "0" * 64})
            return plan.model_copy(update={"clips": (clip, *plan.clips[1:])})
        return plan

    monkeypatch.setattr(budget_plan, "build_experiment_plan", changed)
    with pytest.raises(ValueError, match="audio differs"):
        build_budget_plans(budget_config, task=TranscriptionTask.CHORDS)


def test_cli_writes_private_queue_and_refuses_overwrite(
    budget_config, tmp_path, capsys
):
    destination = tmp_path / "frozen"
    args = [
        str(budget_config),
        str(destination),
        "--task",
        "chords",
        "--budget",
        "low",
        "--budget",
        "high",
    ]
    budget_plan.main(args)
    result = json.loads(capsys.readouterr().out)
    assert result["dispatched"] == 0 and result["plans"] == 2 and result["trials"] == 16
    queue = ExperimentQueue.model_validate_json(
        (destination / "queue.json").read_bytes()
    )
    before = {p: p.read_bytes() for p in destination.iterdir()}
    for name in queue.plans:
        path = destination / name
        validate_experiment(parse_experiment_plan(path.read_bytes()))
        assert path.stat().st_mode & 0o777 == 0o600
    assert destination.stat().st_mode & 0o777 == 0o700
    with pytest.raises(SystemExit):
        budget_plan.main(args)
    assert before == {p: p.read_bytes() for p in destination.iterdir()}


@pytest.mark.parametrize("changed", ["source_config", "audio"])
def test_source_and_audio_drift_fail_before_dispatch(budget_config, changed):
    plan = build_budget_plans(budget_config, task=TranscriptionTask.CHORDS)[0]
    if changed == "source_config":
        budget_config.write_bytes(budget_config.read_bytes() + b" ")
    else:
        clip = plan.clips[0]
        audio = Path(clip.root) / clip.case.source_path
        audio.write_bytes(audio.read_bytes() + b" ")
    with pytest.raises(ValueError):
        validate_experiment(plan)


@pytest.mark.parametrize(
    "change", ["legacy_direct", "guided_python", "extra_arm", "prompt_file"]
)
def test_matched_budget_planner_rejects_unmatched_controls(budget_config, change):
    config = json.loads(budget_config.read_text())
    if change == "legacy_direct":
        config["conditions"][0]["mode"] = "direct"
    elif change == "guided_python":
        config["conditions"][1]["mode"] = "python"
    elif change == "extra_arm":
        config["conditions"].append({"condition": "extra", "text": "extra"})
    else:
        config["datasets"][0]["prompts"] = "private-prompts.json"
    budget_config.write_text(json.dumps(config))
    with pytest.raises(ValueError, match="pair|prompt files"):
        build_budget_plans(budget_config, task=TranscriptionTask.CHORDS)
