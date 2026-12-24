import hashlib
import json
from datetime import UTC, datetime, timedelta

import modal

from runner.modal_sandbox import SANDBOX_APP

MAX_EXPERIMENT_TAG_BYTES = (
    512 - sum(map(len, ("experiment_id", "trial_id", "reservation_id"))) - 2 * 64
)


def experiment_tag(experiment_id: str) -> str:
    raw = experiment_id.encode()
    if len(raw) > MAX_EXPERIMENT_TAG_BYTES:
        return "sha256:" + hashlib.sha256(raw).hexdigest()
    return experiment_id


def print_sandbox_costs(experiment_id: str, hours: int) -> None:
    if not experiment_id or not 1 <= hours <= 168:
        raise ValueError("Provide an experiment ID and 1–168 UTC hour buckets")
    since = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=hours - 1
    )
    app = modal.App.lookup(SANDBOX_APP, create_if_missing=False)
    groups = app.sandboxes.stats(
        since=since,
        tags={"experiment_id": experiment_tag(experiment_id)},
        group_by_tags=["trial_id", "reservation_id"],
    )
    print(
        json.dumps(
            {
                "experiment_id": experiment_id,
                "since": since.isoformat(),
                "observations": [
                    {
                        "trial_id": g.tags.get("trial_id"),
                        "reservation_id": g.tags.get("reservation_id"),
                        "cost_usd": str(g.cost),
                    }
                    for g in groups
                ],
            },
            indent=2,
        )
    )
