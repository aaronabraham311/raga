import json
import os
import socket
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, call

import pytest
from spending_helpers import SyntheticAuthority, policy_for
from test_transcription import (
    FixtureSandbox,
    RecordingTransport,
    _json_prediction,
    _reply,
    _single,
)
from test_transcription import transcription_plan as transcription_plan

from evals import batch
from evals.enums import ExperimentMode, ExperimentStop
from evals.experiment import _request
from evals.experiment_plan import trial_ledger
from evals.experiment_queue import run_queue
from evals.registry import ExperimentRegistry
from evals.spending.authority import FileBudgetAuthority
from evals.spending.enums import ExpenseKind, ReservationStatus
from evals.spending.guard import QueueSpendingGuard
from evals.spending.parsers import parse_spending_state
from evals.spending.schemas import AuthoritySnapshot, VerifiedCharge
from evals.transcription import TranscriptionExecutor
from runner.enums import TranscriptionMode


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )


def queue_fixture(tmp_path, transcription_plan, *, mode=TranscriptionMode.DIRECT):
    first = _single(transcription_plan, mode=mode)
    second = first.model_copy(update={"experiment_id": "second-budget-plan"})
    plans = (first, second)
    names = []
    for index, plan in enumerate(plans):
        path = tmp_path / f"plan-{index}.json"
        path.write_text(plan.model_dump_json())
        names.append(path.name)
    config = tmp_path / "queue-config.json"
    config.write_text(json.dumps({"v": 1, "plans": names}))
    return config, plans


def execute(
    config, root, plans, *, authority=None, policy=None, transport=None, **kwargs
):
    return run_queue(
        config,
        root,
        mode=ExperimentMode.RUN,
        executor=TranscriptionExecutor(
            transport=transport
            or RecordingTransport([_reply(text=_json_prediction(), cost=0.006)] * 2)
        ),
        spending_policy=policy or policy_for(plans),
        spending_authority=authority or SyntheticAuthority(),
        **kwargs,
    )


def state(root):
    return parse_spending_state((root / "spending-state.json").read_bytes())


def test_two_individually_affordable_experiments_share_one_cap(
    transcription_plan, tmp_path
):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    transport = RecordingTransport([_reply(text=_json_prediction(), cost=0.006)] * 2)
    root = tmp_path / "queue"
    first = execute(config, root, plans, transport=transport)
    assert first.stop_reason == ExperimentStop.BUDGET_LIMIT
    assert [r.complete for r in first.experiments] == [1, 0]
    assert len(transport.bodies) == 1
    original = next(root.glob("experiments/*/attempts/*/*/result.json")).read_bytes()
    resumed = execute(config, root, plans, transport=transport)
    assert resumed.stop_reason == ExperimentStop.BUDGET_LIMIT
    assert len(transport.bodies) == 1
    assert (
        next(root.glob("experiments/*/attempts/*/*/result.json")).read_bytes()
        == original
    )
    report = json.loads((root / "spending-report.json").read_text())
    assert report["model"] == {
        "settled_usd": "0.006",
        "reserved_usd": "0",
        "remaining_usd": "0.004",
        "unresolved": 0,
    }
    assert len(state(root).reservations) == 1


def test_exact_cap_and_per_experiment_limit(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    good = execute(
        config, tmp_path / "exact", plans, policy=policy_for(plans, total="0.012")
    )
    assert good.stop_reason == ExperimentStop.FINISHED
    assert sum(r.complete for r in good.experiments) == 2


def test_per_experiment_limit_blocks_with_queue_headroom(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    transport = RecordingTransport()
    report = execute(
        config,
        tmp_path / "queue",
        plans,
        policy=policy_for(plans, total="1", per_experiment="0.005"),
        transport=transport,
    )
    assert report.stop_reason == ExperimentStop.BUDGET_LIMIT
    assert not transport.bodies


def test_ledger_amount_must_match_receipt(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    root = tmp_path / "queue"
    execute(config, root, plans)
    ledger = json.loads((root / "spending-state.json").read_text())
    ledger["reservations"][0]["amount_usd"] = "0"
    (root / "spending-state.json").write_text(json.dumps(ledger))
    with pytest.raises(ValueError, match="amount differs"):
        execute(config, root, plans)


@pytest.mark.parametrize(
    "problem",
    [
        "stale",
        "missing-price",
        "missing-credit",
        "depleted-key",
        "provider",
        "authority-error",
    ],
)
def test_invalid_authority_blocks_before_transport(
    transcription_plan, tmp_path, problem
):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    authority = SyntheticAuthority()
    if problem == "stale":
        authority.age_s = 31
    elif problem == "missing-price":
        authority.bounded = False
    elif problem == "missing-credit":
        authority.available_usd = None
    elif problem == "depleted-key":
        authority.key_remaining_usd = Decimal("0.005")
    elif problem == "provider":
        authority.provider_override = "different-provider"
    else:
        authority.model_quote = MagicMock(side_effect=RuntimeError("unavailable"))
    transport = RecordingTransport()
    report = execute(
        config, tmp_path / "queue", plans, authority=authority, transport=transport
    )
    assert report.stop_reason in (
        ExperimentStop.BUDGET_LIMIT,
        ExperimentStop.ROUTE_CHANGED,
        ExperimentStop.RECONCILIATION_REQUIRED,
    )
    assert not transport.bodies
    assert not state(tmp_path / "queue").reservations


def test_concurrent_account_spend_is_checked_again(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    authority = SyntheticAuthority()
    transport = RecordingTransport()

    def spending_transport(body, timeout):
        result = transport(body, timeout)
        authority.available_usd = Decimal("0.003")
        return result

    report = execute(
        config,
        tmp_path / "queue",
        plans,
        authority=authority,
        transport=spending_transport,
        policy=policy_for(plans, total="0.02"),
    )
    assert len(transport.bodies) == 1
    assert report.stop_reason == ExperimentStop.BUDGET_LIMIT


def test_provider_queue_requires_authority_not_just_estimate(
    transcription_plan, tmp_path
):
    config, _ = queue_fixture(tmp_path, transcription_plan)
    transport = RecordingTransport()
    with pytest.raises(ValueError, match="fresh bounded authority"):
        run_queue(
            config,
            tmp_path / "queue",
            mode=ExperimentMode.RUN,
            executor=TranscriptionExecutor(transport=transport),
            budget_usd=1,
            estimated_attempt_cost_usd=0.001,
        )
    assert not transport.bodies


def test_every_model_turn_reserves_separately(transcription_plan, tmp_path):
    config, plans = queue_fixture(
        tmp_path, transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN
    )
    draft = json.dumps({"final": False, "prediction": json.loads(_json_prediction())})
    transport = RecordingTransport([_reply(text=draft, cost=0.004)])
    report = execute(
        config,
        tmp_path / "queue",
        plans,
        transport=transport,
        authority=SyntheticAuthority(maximum_usd=Decimal("0.004")),
        policy=policy_for(plans, total="0.006"),
    )
    assert len(transport.bodies) == 1
    assert report.stop_reason == ExperimentStop.BUDGET_LIMIT
    assert sum(r.known_model_cost_usd for r in report.experiments) == 0.004


def test_tagged_sandboxes_share_app_across_queue_resume(
    transcription_plan, tmp_path, monkeypatch
):
    config, plans = queue_fixture(
        tmp_path, transcription_plan, mode=TranscriptionMode.AUTONOMOUS
    )
    root = tmp_path / "queue"
    lookup = MagicMock()
    image = MagicMock()
    image.return_value.uv_pip_install.return_value.object_id = "im-tagged"
    sandboxes = [MagicMock(object_id=f"sb-{n}") for n in range(2)]
    for sandbox in sandboxes:
        sandbox.exec.return_value.stdout = [_json_prediction().encode()]
        sandbox.exec.return_value.wait.return_value = 0
    create = MagicMock(side_effect=sandboxes)
    monkeypatch.setattr("runner.modal_sandbox.modal.App.lookup", lookup)
    monkeypatch.setattr("runner.modal_sandbox.modal.Image.debian_slim", image)
    monkeypatch.setattr("runner.modal_sandbox.modal.Sandbox.create", create)
    transport = RecordingTransport([_reply(action={"name": "submit"}) for _ in plans])
    policy = policy_for(plans, total="1", sandbox="1")
    execute(config, root, plans, policy=policy, transport=transport, max_trials=1)
    report = execute(config, root, plans, policy=policy, transport=transport)
    assert all(x.complete == 1 for x in report.experiments)
    assert len(transport.bodies) == create.call_count == 2
    assert lookup.call_args_list == [call("raga-sandboxes", create_if_missing=True)] * 2
    reservations = {
        r.sandbox_id: r
        for r in state(root).reservations
        if r.kind == ExpenseKind.SANDBOX
    }
    assert set(reservations) == {"sb-0", "sb-1"}
    for plan, remote, created in zip(
        plans, sandboxes, create.call_args_list, strict=True
    ):
        entry = reservations[remote.object_id]
        assert entry.status == ReservationStatus.SETTLED
        assert created.kwargs["app"] is lookup.return_value
        assert created.kwargs["block_network"] is True
        assert created.kwargs["tags"] == {
            "experiment_id": plan.experiment_id,
            "trial_id": trial_ledger(plan)[0].id,
            "reservation_id": entry.id,
        }
        assert entry.id not in str(transport.bodies)
        remote.terminate.assert_called_once_with(wait=True)


def test_direct_queue_never_looks_up_app(transcription_plan, tmp_path, monkeypatch):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    lookup = MagicMock()
    monkeypatch.setattr("runner.modal_sandbox.modal.App.lookup", lookup)
    report = execute(
        config, tmp_path / "queue", plans, policy=policy_for(plans, total="1")
    )
    assert all(x.complete == 1 for x in report.experiments)
    lookup.assert_not_called()


def test_sandbox_needs_separate_allowance_before_creation(transcription_plan, tmp_path):
    config, plans = queue_fixture(
        tmp_path, transcription_plan, mode=TranscriptionMode.AUTONOMOUS
    )
    factory = MagicMock(side_effect=AssertionError("not approved"))
    report = run_queue(
        config,
        tmp_path / "queue",
        mode=ExperimentMode.RUN,
        executor=TranscriptionExecutor(
            transport=RecordingTransport(), create_sandbox=factory
        ),
        spending_policy=policy_for(plans),
        spending_authority=SyntheticAuthority(),
    )
    assert report.stop_reason == ExperimentStop.BUDGET_LIMIT
    factory.assert_not_called()


def test_missing_sandbox_receipt_retains_ceiling_and_stops_next_trial(
    transcription_plan, tmp_path
):
    config, plans = queue_fixture(
        tmp_path, transcription_plan, mode=TranscriptionMode.AUTONOMOUS
    )
    sandbox = FixtureSandbox()
    sandbox.files["/tmp/raga/prediction.json"] = _json_prediction().encode()
    factory = MagicMock(return_value=sandbox)
    transport = RecordingTransport([_reply(action={"name": "submit"}, cost=0.001)])
    root = tmp_path / "queue"
    report = run_queue(
        config,
        root,
        mode=ExperimentMode.RUN,
        executor=TranscriptionExecutor(transport=transport, create_sandbox=factory),
        spending_policy=policy_for(plans, sandbox="0.01"),
        spending_authority=SyntheticAuthority(sandbox_cost=None),
    )
    assert report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    assert len(transport.bodies) == 1 and factory.call_count == 1 and sandbox.terminated
    pending = [e for e in state(root).reservations if e.kind == ExpenseKind.SANDBOX]
    assert len(pending) == 1 and pending[0].status == ReservationStatus.DISPATCHED
    assert (
        json.loads((root / "spending-report.json").read_text())["sandbox"][
            "reserved_usd"
        ]
        == "0.003"
    )


def test_policy_or_ledger_loss_cannot_reset_spending(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    root = tmp_path / "queue"
    execute(config, root, plans)
    with pytest.raises(ValueError, match="policy changed"):
        execute(config, root, plans, policy=policy_for(plans, total="10"))
    (root / "spending-state.json").unlink()
    with pytest.raises(ValueError, match="ledger missing"):
        execute(config, root, plans)


@pytest.mark.parametrize(
    "point",
    [
        "before-intent",
        "after-authorize",
        "after-send",
        "before-settlement",
        "after-turn",
    ],
)
def test_process_death_reconciles_or_pauses_without_resend(
    transcription_plan, tmp_path, point
):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    policy = policy_for(plans, total="0.02")
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(policy.model_dump_json())
    root = tmp_path / "queue"
    calls = tmp_path / "calls.jsonl"
    result = subprocess.run(
        [
            sys.executable,
            "tests/spending_worker.py",
            str(config),
            str(root),
            str(policy_path),
            str(calls),
            point,
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env=os.environ.copy(),
    )
    assert result.returncode == 81, result.stdout + result.stderr
    previous = calls.read_text().splitlines() if calls.exists() else []
    transport = RecordingTransport([_reply(text=_json_prediction(), cost=0.006)] * 2)
    report = execute(config, root, plans, policy=policy, transport=transport)
    if point in ("after-authorize", "after-send"):
        assert report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
        assert not transport.bodies
    else:
        assert report.stop_reason == ExperimentStop.FINISHED
        assert sum(r.complete for r in report.experiments) == 2
        assert len(previous) + len(transport.bodies) == 2
        assert sum(
            e.amount_usd or Decimal(0) for e in state(root).reservations
        ) == Decimal("0.012")


def test_unknown_bill_can_be_reconciled_once_without_retry(
    transcription_plan, tmp_path
):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    root = tmp_path / "queue"
    policy = policy_for(plans, total="0.02")
    transport = MagicMock(side_effect=TimeoutError("ambiguous provider send"))
    report = execute(config, root, plans, policy=policy, transport=transport)
    assert report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    saved = state(root)
    charge = VerifiedCharge(
        v=1,
        reservation_id=saved.reservations[0].id,
        amount_usd=Decimal("0.006"),
        receipt_id="verified-provider-generation",
        source="synthetic provider ledger",
    )
    with ExperimentRegistry() as registry:
        guard = QueueSpendingGuard(
            root, saved.queue_sha256, policy, SyntheticAuthority(), registry=registry
        )
        guard.record_model_charge(charge)
        guard.record_model_charge(charge)
    next_transport = RecordingTransport([_reply(text=_json_prediction(), cost=0.006)])
    resumed = execute(config, root, plans, policy=policy, transport=next_transport)
    assert resumed.stop_reason == ExperimentStop.FINISHED
    assert transport.call_count == len(next_transport.bodies) == 1
    assert sum(e.amount_usd or Decimal(0) for e in state(root).reservations) == Decimal(
        "0.012"
    )


def test_receipt_tampering_is_not_a_lower_budget(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    root = tmp_path / "queue"
    execute(config, root, plans)
    receipt = next(root.glob("experiments/*/attempts/*/*/requests/*/turn.json"))
    raw = json.loads(receipt.read_text())
    raw["turn"]["usage"]["cost_usd"] = 0
    receipt.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="evidence is missing or changed"):
        execute(config, root, plans)


def test_cli_reads_explicit_policy_and_fresh_authority_snapshot(
    transcription_plan, tmp_path, monkeypatch, capsys
):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    policy = policy_for(plans)
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(policy.model_dump_json())
    trial = trial_ledger(plans[0])[0]
    request = _request(trial, plans[0].clips[0], plans[0])
    snapshot = AuthoritySnapshot(
        v=1,
        model_quotes=(
            SyntheticAuthority().model_quote(request, request.route.max_output_tokens),
        ),
    )
    snapshot_path = tmp_path / "authority.json"
    snapshot_path.write_text(snapshot.model_dump_json())
    transport = RecordingTransport([_reply(text=_json_prediction(), cost=0.006)] * 2)
    monkeypatch.setattr(
        "evals.experiment_cli.TranscriptionExecutor",
        lambda: TranscriptionExecutor(transport=transport),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evals.batch",
            "queue",
            str(config),
            str(tmp_path / "queue"),
            "--mode",
            "run",
            "--spending-policy",
            str(policy_path),
            "--spending-snapshot",
            str(snapshot_path),
        ],
    )
    batch.main()
    report = json.loads(capsys.readouterr().out)
    assert report["stop_reason"] == "budget_limit" and len(transport.bodies) == 1


def test_unlocked_spending_ledger_is_rejected(transcription_plan, tmp_path):
    _, plans = queue_fixture(tmp_path, transcription_plan)
    with pytest.raises(ValueError, match="registry lock"):
        QueueSpendingGuard(
            tmp_path / "queue",
            "0" * 64,
            policy_for(plans),
            SyntheticAuthority(),
            registry=ExperimentRegistry(),
        )


def test_reused_credit_snapshot_deducts_our_settlements(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    trial = trial_ledger(plans[0])[0]
    request = _request(trial, plans[0].clips[0], plans[0])
    quote = SyntheticAuthority(
        available_usd=Decimal("0.01"), key_remaining_usd=Decimal("0.01")
    ).model_quote(request, request.route.max_output_tokens)
    snapshot = tmp_path / "authority.json"
    snapshot.write_text(AuthoritySnapshot(v=1, model_quotes=(quote,)).model_dump_json())
    authority = FileBudgetAuthority(snapshot)
    transport = RecordingTransport([_reply(text=_json_prediction(), cost=0.006)] * 2)
    root = tmp_path / "queue"
    policy = policy_for(plans, total="0.1", per_experiment="0.1")
    report = execute(
        config, root, plans, authority=authority, policy=policy, transport=transport
    )
    assert report.stop_reason == ExperimentStop.BUDGET_LIMIT
    assert len(transport.bodies) == 1
    assert state(root).reservations[0].settled_at >= quote.observed_at
    renewed_expiry = quote.model_copy(
        update={"expires_at": datetime.now(UTC) + timedelta(seconds=60)}
    )
    snapshot.write_text(
        AuthoritySnapshot(v=1, model_quotes=(renewed_expiry,)).model_dump_json()
    )
    again = execute(
        config, root, plans, authority=authority, policy=policy, transport=transport
    )
    assert (
        again.stop_reason == ExperimentStop.BUDGET_LIMIT and len(transport.bodies) == 1
    )
    now = datetime.now(UTC)
    fresh = quote.model_copy(
        update={
            "observed_at": now,
            "expires_at": now + timedelta(seconds=60),
            "available_usd": Decimal("0.006"),
            "key_remaining_usd": Decimal("0.006"),
        }
    )
    snapshot.write_text(AuthoritySnapshot(v=1, model_quotes=(fresh,)).model_dump_json())
    finished = execute(
        config, root, plans, authority=authority, policy=policy, transport=transport
    )
    assert (
        finished.stop_reason == ExperimentStop.FINISHED and len(transport.bodies) == 2
    )


def test_reused_sandbox_credit_snapshot_deducts_settled_receipts(
    transcription_plan, tmp_path
):
    config, plans = queue_fixture(
        tmp_path, transcription_plan, mode=TranscriptionMode.AUTONOMOUS
    )
    trial = trial_ledger(plans[0])[0]
    request = _request(trial, plans[0].clips[0], plans[0])
    authority = SyntheticAuthority()
    quote = authority.sandbox_quote(request).model_copy(
        update={"available_usd": Decimal("0.004")}
    )
    authority.sandbox_quote = MagicMock(return_value=quote)
    sandbox = FixtureSandbox()
    sandbox.files["/tmp/raga/prediction.json"] = _json_prediction().encode()
    factory = MagicMock(return_value=sandbox)
    transport = RecordingTransport([_reply(action={"name": "submit"}, cost=0.001)] * 2)
    root = tmp_path / "queue"
    report = run_queue(
        config,
        root,
        mode=ExperimentMode.RUN,
        executor=TranscriptionExecutor(transport=transport, create_sandbox=factory),
        spending_policy=policy_for(
            plans, total="0.1", per_experiment="0.1", sandbox="0.1"
        ),
        spending_authority=authority,
    )
    assert report.stop_reason == ExperimentStop.BUDGET_LIMIT
    assert len(transport.bodies) == factory.call_count == 1
    expenses = [
        entry for entry in state(root).reservations if entry.kind == ExpenseKind.SANDBOX
    ]
    assert len(expenses) == 1 and expenses[0].amount_usd == Decimal("0.002")
    assert expenses[0].settled_at >= quote.observed_at
