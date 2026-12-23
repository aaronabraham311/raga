import fcntl
import hashlib
import io
import json
import struct
import wave
from pathlib import Path
from unittest.mock import MagicMock, create_autospec

import pytest

from evals.batch import create_plan, run_batch
from evals.enums import DatasetSplit
from runner.enums import AgentInputMode
from runner.models import ModelAdapter, OpenRouterModel
from runner.sandbox import Sandbox
from runner.schemas import AgentLimits, ModelTurn, ModelUsage, Submit


def _hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _dataset(root: Path, name: str, *, melody: bool = False) -> Path:
    root = root / name
    root.mkdir()
    cases = []
    for index in range(3):
        case_id = f"{index + 1:032x}"
        task = "melody" if melody else "chords"
        frames = struct.pack("<4h", index, 2, 3, 4)
        output = io.BytesIO()
        with wave.open(output, "wb") as audio:
            audio.setparams((1, 2, 4, 0, "NONE", "not compressed"))
            audio.writeframes(frames)
        source = output.getvalue()
        (root / f"{index}.wav").write_bytes(source)
        references = []
        for annotator in ("A1", "A2") if melody else ("chords",):
            event = {"start": 0, "end": 1}
            event.update(
                {"midi": 60 if annotator == "A1" else 62}
                if melody
                else {"chord": "A:maj"}
            )
            raw = json.dumps({"v": 1, "task": task, "events": [event]}).encode()
            path = f"{index}-{annotator}.json"
            (root / path).write_bytes(raw)
            references.append(
                {
                    "id": f"{annotator}-sha256-{_hash(raw)}",
                    "path": path,
                    "sha256": _hash(raw),
                }
            )
        cases.append(
            {
                "id": case_id,
                "recording_id": str(index),
                "group_id": str(index),
                "split": "held_out" if index == 2 else "development",
                "source_path": f"{index}.wav",
                "source_sha256": _hash(source),
                "crop": {"start_frame": 0, "end_frame": 4},
                "task": task,
                "prepared_pcm_sha256": _hash(frames),
                "references": references,
            }
        )
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "v": 1,
                "dataset": name,
                "release": "test",
                "manifest_version": "test",
                "provenance": "synthetic",
                "usage_rights": "synthetic",
                "preprocessing_version": 1,
                "cases": cases,
            }
        )
    )
    return root


def _plan(roots, *, limit=1):
    return create_plan(
        roots,
        split=DatasetSplit.DEVELOPMENT,
        limit_per_dataset=limit,
        model=OpenRouterModel(),
        input_mode=AgentInputMode.TOOLS_ONLY,
        limits=AgentLimits(max_turns=1, max_output_tokens=16),
    )


def _model(plan, *responses):
    model = create_autospec(ModelAdapter, instance=True, spec_set=True)
    model.name = plan.model
    model.supports_audio = False
    model.respond.side_effect = responses
    return model


def _response(cost=0.01, *, failed=False):
    return ModelTurn(
        action=None if failed else Submit(),
        error="test failure" if failed else None,
        usage=ModelUsage(input_tokens=100, output_tokens=16, cost_usd=cost),
    )


def _sandbox(*, melody=False):
    sandbox = create_autospec(
        Sandbox,
        instance=True,
        spec_set=True,
        sandbox_id="test-sandbox",
        image_revision="test-image",
    )
    event = {"start": 0, "end": 1}
    event.update({"midi": 60} if melody else {"chord": "A"})
    sandbox.read.return_value = json.dumps(
        {"v": 1, "task": "melody" if melody else "chords", "events": [event]}
    ).encode()
    return sandbox


def test_three_datasets_budget_resume_and_independent_metrics(tmp_path):
    roots = [
        _dataset(tmp_path, "GuitarSet"),
        _dataset(tmp_path, "AAM"),
        _dataset(tmp_path, "vocadito", melody=True),
    ]
    plan = _plan(roots)
    model = _model(plan, _response(), _response(), _response())
    factory = MagicMock(side_effect=[_sandbox(), _sandbox(), _sandbox(melody=True)])
    batch = tmp_path / "batch"
    preview = run_batch(
        batch, plan, model, factory, budget_usd=0.02, estimated_attempt_cost_usd=0.02
    )
    assert preview["estimated_remaining_cost_usd"] == 0.06
    assert preview["stop_reason"] == "planned"
    factory.assert_not_called()
    model.respond.assert_not_called()

    partial = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=0.02,
        estimated_attempt_cost_usd=0.01,
        execute=True,
    )
    assert partial["stop_reason"] == "budget_limit"
    assert partial["known_model_cost_usd"] == 0.02
    assert partial["datasets"]["vocadito"]["skipped"] == 1
    assert partial["datasets"]["GuitarSet"]["valid"] == 1
    assert partial["datasets"]["AAM"]["macro_metrics"]["reference"][
        "major_minor_accuracy"
    ] == {"mean": 1.0, "case_count": 1}
    assert factory.call_count == model.respond.call_count == 2

    finished = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=0.03,
        estimated_attempt_cost_usd=0.01,
        execute=True,
    )
    assert finished["stop_reason"] == "finished"
    assert finished["known_model_cost_usd"] == 0.03
    assert finished["estimated_remaining_cost_usd"] == 0
    assert factory.call_count == model.respond.call_count == 3
    scores = finished["datasets"]["vocadito"]["macro_metrics"]
    assert scores["A1"]["note_f1"]["mean"] == 1
    assert scores["A2"]["note_f1"]["mean"] == 0
    assert scores["best_reference"]["note_f1"]["mean"] == 1
    assert json.loads((batch / "report.json").read_text()) == finished

    repeated = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=0.03,
        estimated_attempt_cost_usd=0.01,
        execute=True,
        retry_failed=True,
    )
    assert repeated == finished
    assert factory.call_count == 3
    assert model.respond.call_count == 3


def test_interrupted_request_requires_reconciliation_before_retry(tmp_path):
    root = _dataset(tmp_path, "GuitarSet")
    plan = _plan([root], limit=2)
    model = _model(plan, _response(), KeyboardInterrupt(), _response())
    factory = MagicMock(side_effect=[_sandbox(), _sandbox(), _sandbox()])
    batch = tmp_path / "batch"

    with pytest.raises(KeyboardInterrupt):
        run_batch(
            batch,
            plan,
            model,
            factory,
            budget_usd=1,
            estimated_attempt_cost_usd=0.01,
            execute=True,
        )
    assert model.respond.call_count == 2

    blocked = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        execute=True,
        retry_failed=True,
    )
    assert blocked["stop_reason"] == "reconciliation_required"
    dataset = blocked["datasets"]["GuitarSet"]
    assert dataset["valid"] == 1 and dataset["failed"] == 1
    uncertain = dataset["cases"][1]["attempts"][0]
    assert uncertain["requests_missing_cost"] == ["model-1"]
    assert uncertain["cost_usd"] is None
    assert factory.call_count == 2

    reconciled = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        execute=True,
        retry_failed=True,
        reconciliations={uncertain["attempt_id"]: 0.005},
    )
    dataset = reconciled["datasets"]["GuitarSet"]
    assert dataset["attempted"] == 2 and dataset["valid"] == 2
    assert dataset["failed"] == 0 and dataset["attempt_count"] == 3
    assert dataset["known_model_cost_usd"] == 0.025
    assert dataset["uncertain_cost_attempt_count"] == 0
    assert model.respond.call_count == 3
    assert (
        run_batch(
            batch, plan, model, factory, budget_usd=1, estimated_attempt_cost_usd=0.01
        )["known_model_cost_usd"]
        == 0.025
    )


def test_failed_usage_is_counted_and_retry_is_explicit(tmp_path):
    plan = _plan([_dataset(tmp_path, "AAM")])
    model = _model(plan, _response(0.004, failed=True), _response(0.006))
    factory = MagicMock(side_effect=[_sandbox(), _sandbox()])
    batch = tmp_path / "batch"
    failed = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=0.02,
        estimated_attempt_cost_usd=0.01,
        execute=True,
    )
    dataset = failed["datasets"]["AAM"]
    assert dataset["failed"] == 1 and dataset["known_model_cost_usd"] == 0.004
    assert dataset["cases"][0]["attempts"][0]["input_tokens_reported"] == 100
    run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=0.02,
        estimated_attempt_cost_usd=0.01,
        execute=True,
    )
    assert model.respond.call_count == 1
    retried = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=0.02,
        estimated_attempt_cost_usd=0.01,
        execute=True,
        retry_failed=True,
    )
    assert retried["datasets"]["AAM"]["attempt_count"] == 2
    assert retried["known_model_cost_usd"] == 0.01


def test_estimate_overshoot_stops_further_dispatch(tmp_path):
    plan = _plan([_dataset(tmp_path, "AAM")], limit=2)
    model = _model(plan, _response(0.03))
    factory = MagicMock(return_value=_sandbox())
    report = run_batch(
        tmp_path / "batch",
        plan,
        model,
        factory,
        budget_usd=0.02,
        estimated_attempt_cost_usd=0.01,
        execute=True,
    )
    assert report["known_model_cost_usd"] == 0.03
    assert report["stop_reason"] == "budget_limit"
    assert report["datasets"]["AAM"]["skipped"] == 1
    assert factory.call_count == 1


def test_plan_changes_and_concurrent_runs_rejected(tmp_path):
    root = _dataset(tmp_path, "AAM")
    plan = _plan([root])
    model = _model(plan)
    factory = MagicMock()
    batch = tmp_path / "batch"
    run_batch(
        batch, plan, model, factory, budget_usd=0.01, estimated_attempt_cost_usd=0.01
    )
    with pytest.raises(ValueError, match="configuration changed"):
        run_batch(
            batch,
            _plan([root], limit=2),
            model,
            factory,
            budget_usd=0.01,
            estimated_attempt_cost_usd=0.01,
            execute=True,
        )
    with (batch / ".lock").open("r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="already running"):
            run_batch(
                batch,
                plan,
                model,
                factory,
                budget_usd=0.01,
                estimated_attempt_cost_usd=0.01,
                execute=True,
            )
    with (root / "manifest.json").open("a") as file:
        file.write("\n")
    with pytest.raises(ValueError, match="manifest changed"):
        run_batch(
            batch,
            plan,
            model,
            factory,
            budget_usd=0.01,
            estimated_attempt_cost_usd=0.01,
            execute=True,
        )
    factory.assert_not_called()


def test_completed_result_with_missing_billing_is_never_repeated(tmp_path):
    plan = _plan([_dataset(tmp_path, "AAM")])
    model = _model(plan, _response(None))
    factory = MagicMock(return_value=_sandbox())
    batch = tmp_path / "batch"
    result = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        execute=True,
    )
    assert result["stop_reason"] == "reconciliation_required"
    attempt = result["datasets"]["AAM"]["cases"][0]["attempts"][0]
    assert attempt["status"] == "complete"
    report = run_batch(
        batch,
        plan,
        model,
        factory,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        execute=True,
        retry_failed=True,
        reconciliations={attempt["attempt_id"]: 0.01},
    )
    assert report["datasets"]["AAM"]["valid"] == 1
    assert model.respond.call_count == 1


def test_score_error_does_not_repeat_completed_prediction(tmp_path, monkeypatch):
    from evals import batch as batch_module

    plan = _plan([_dataset(tmp_path, "AAM")])
    model = _model(plan, _response())
    factory = MagicMock(return_value=_sandbox())
    root = tmp_path / "batch"
    scorer = batch_module.score_attempt
    monkeypatch.setattr(
        batch_module,
        "score_attempt",
        MagicMock(side_effect=ValueError("test scoring error")),
    )
    report = run_batch(
        root,
        plan,
        model,
        factory,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        execute=True,
    )
    dataset = report["datasets"]["AAM"]
    assert dataset["valid"] == 0 and dataset["failed"] == 1
    assert dataset["cases"][0]["attempts"][0]["score_error"] == "test scoring error"
    monkeypatch.setattr(batch_module, "score_attempt", scorer)
    report = run_batch(
        root,
        plan,
        model,
        factory,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        execute=True,
        retry_failed=True,
    )
    assert report["datasets"]["AAM"]["valid"] == 1
    assert model.respond.call_count == 1
