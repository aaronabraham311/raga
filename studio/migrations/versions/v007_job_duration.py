import json
import math
import re
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from studio.files import confined_file, read_regular

revision = "0007_job_duration"
down_revision = "0006_optional_job_budget"
branch_labels = None
depends_on = None


def _duration(root: Path, job_id: str) -> float | None:
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        return None
    try:
        path = confined_file(root, f"jobs/{job_id}/attempt/session.json", 65536)
        data = json.loads(read_regular(path, 65536))
        elapsed = data.get("elapsed_seconds") if isinstance(data, dict) else None
        if (
            isinstance(elapsed, (int, float))
            and not isinstance(elapsed, bool)
            and math.isfinite(elapsed)
            and elapsed >= 0
        ):
            return float(elapsed)
    except OSError, ValueError, OverflowError:
        pass
    return None


def upgrade() -> None:
    with op.batch_alter_table("jobs") as batch:
        batch.add_column(sa.Column("duration_seconds", sa.Float()))
        batch.create_check_constraint(
            "ck_jobs_duration", "duration_seconds IS NULL OR duration_seconds >= 0"
        )
    connection = op.get_bind()
    database = connection.engine.url.database
    if database is None:
        raise RuntimeError("Expected a local library database path")
    root = Path(database).parent
    for job_id in connection.execute(sa.text("SELECT id FROM jobs")).scalars():
        duration = _duration(root, job_id)
        if duration is not None:
            connection.execute(
                sa.text("UPDATE jobs SET duration_seconds = :duration WHERE id = :id"),
                {"duration": duration, "id": job_id},
            )


def downgrade() -> None:
    raise RuntimeError("Restore a library backup to downgrade")
