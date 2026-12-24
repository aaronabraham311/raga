import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from modal.exception import NotFoundError
from modal.types import SandboxGroupStats

from evals import batch
from evals.spending.guard import SandboxAllowance


def test_costs_group_retries_without_creating_app(monkeypatch, capsys):
    lookup = MagicMock()
    stats = lookup.return_value.sandboxes.stats
    trial = "a" * 64
    stats.return_value = [
        SandboxGroupStats(
            tags={"trial_id": trial, "reservation_id": key},
            cost=Decimal(value),
            cost_by_resource={},
        )
        for key, value in [("b" * 64, "0.00123456"), ("c" * 64, "0.00200000")]
    ]
    monkeypatch.setattr("modal.App.lookup", lookup)
    monkeypatch.setattr(
        sys, "argv", ["evals.batch", "sandbox-costs", "test-run", "--hours", "24"]
    )
    before = datetime.now(UTC)
    batch.main()
    report = json.loads(capsys.readouterr().out)
    since = datetime.fromisoformat(report["since"])
    assert (
        before - timedelta(hours=24) <= since <= datetime.now(UTC) - timedelta(hours=23)
    )
    assert since.minute == since.second == since.microsecond == 0
    lookup.assert_called_once_with("raga-sandboxes", create_if_missing=False)
    stats.assert_called_once_with(
        since=since,
        tags={"experiment_id": "test-run"},
        group_by_tags=["trial_id", "reservation_id"],
    )
    assert report["observations"] == [
        {"trial_id": trial, "reservation_id": "b" * 64, "cost_usd": "0.00123456"},
        {"trial_id": trial, "reservation_id": "c" * 64, "cost_usd": "0.00200000"},
    ]


def test_costs_missing_rows_and_oversized_labels(monkeypatch, capsys):
    lookup = MagicMock()
    monkeypatch.setattr("modal.App.lookup", lookup)
    stats = lookup.return_value.sandboxes.stats
    stats.return_value = []
    label = "long-experiment" * 40
    tags = SandboxAllowance(
        trial_id="a" * 64, experiment_id=label, identity="b" * 64
    ).tags
    assert sum(len(k.encode()) + len(v.encode()) for k, v in tags.items()) <= 512
    monkeypatch.setattr(sys, "argv", ["evals.batch", "sandbox-costs", label])
    batch.main()
    assert stats.call_args.kwargs["tags"] == {"experiment_id": tags["experiment_id"]}
    assert json.loads(capsys.readouterr().out)["observations"] == []


def test_costs_missing_app_does_not_create(monkeypatch, capsys):
    lookup = MagicMock(side_effect=NotFoundError("App missing"))
    monkeypatch.setattr("modal.App.lookup", lookup)
    monkeypatch.setattr(sys, "argv", ["evals.batch", "sandbox-costs", "test-run"])
    with pytest.raises(SystemExit) as error:
        batch.main()
    assert error.value.code == 2
    assert "App missing" in capsys.readouterr().err
    lookup.assert_called_once_with("raga-sandboxes", create_if_missing=False)
