import csv
import io
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from evals.analysis.enums import Evidence, Format
from evals.analysis.schemas import Settings


@dataclass(frozen=True)
class Entry:
    locator: str
    payload: str
    evidence: Evidence | None = None
    error: str | None = None


def json_text(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def parse_settings(path: Path) -> Settings:
    return Settings.model_validate_json(path.read_bytes())


def parse_entries(raw: bytes, format: Format) -> Iterator[Entry]:
    if format == Format.JSON:
        yield Entry("$", json_text(json.loads(raw)))
    elif format == Format.JSONL:
        for number, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
            if line.strip():
                try:
                    payload = json_text(json.loads(line))
                except ValueError as exc:
                    yield Entry(
                        f"line:{number}",
                        json_text({"unparsed_text": line}),
                        error=str(exc),
                    )
                else:
                    yield Entry(f"line:{number}", payload)
    elif format == Format.CSV:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
        if reader.fieldnames and len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError("duplicate CSV columns")
        for number, row in enumerate(reader, 1):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"malformed CSV row {number}")
            yield Entry(f"row:{number}", json_text(row))
    else:
        raise ValueError("SQLite requires a read-only snapshot")


def sqlite_entries(path: Path) -> Iterator[Entry]:
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30) as source:
        source.execute("PRAGMA query_only=ON")
        source.execute("PRAGMA trusted_schema=OFF")
        source.execute("BEGIN")
        tables = source.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version' ORDER BY name"
        ).fetchall()
        names = {row[0] for row in tables}
        experiments = {}
        trials = {}
        attempts = {}
        if {"experiments", "trials", "attempts"} <= names:
            experiments = {
                row.get("experiment_id"): {
                    "fresh": Evidence.FRESH,
                    "baselines": Evidence.FRESH,
                    "replay": Evidence.REPLAY,
                    "historical_replay": Evidence.REPLAY,
                    "mock": Evidence.MOCK,
                }.get(row.get("source_kind"), Evidence.UNKNOWN)
                for row in _table_rows(source, "experiments")
            }
            trials = {
                row.get("trial_id"): experiments.get(
                    row.get("experiment_id"), Evidence.UNKNOWN
                )
                for row in _table_rows(source, "trials")
            }
            attempts = {
                row.get("attempt_id"): trials.get(row.get("trial_id"), Evidence.UNKNOWN)
                for row in _table_rows(source, "attempts")
            }
        for (table,) in tables:
            escaped = table.replace('"', '""')
            cursor = source.execute(f'SELECT * FROM "{escaped}"')
            columns = [item[0] for item in cursor.description]
            for number, row in enumerate(cursor, 1):
                value = {
                    key: {"bytes_hex": item.hex()} if isinstance(item, bytes) else item
                    for key, item in zip(columns, row, strict=True)
                }
                evidence = None
                if "attempt_id" in value:
                    evidence = attempts.get(value["attempt_id"])
                elif "trial_id" in value:
                    evidence = trials.get(value["trial_id"])
                elif "experiment_id" in value:
                    evidence = experiments.get(value["experiment_id"])
                yield Entry(f"table:{table}:{number}", json_text(value), evidence)


def _table_rows(source: sqlite3.Connection, table: str) -> Iterator[dict]:
    cursor = source.execute(f'SELECT * FROM "{table}"')
    columns = [item[0] for item in cursor.description]
    for row in cursor:
        yield dict(zip(columns, row, strict=True))
