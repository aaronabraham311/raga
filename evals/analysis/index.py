import csv
import hashlib
import json
import os
import sqlite3
import subprocess
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import batched
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from evals.analysis.database import database_engine
from evals.analysis.enums import Evidence, Format
from evals.analysis.models import DocumentRecord, EntryRecord, SourceRecord
from evals.analysis.parsers import Entry, parse_entries, sqlite_entries
from evals.analysis.schemas import ScanReport

_SKIP = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".next",
}
_FORMATS = {
    ".json": Format.JSON,
    ".jsonl": Format.JSONL,
    ".csv": Format.CSV,
    ".sqlite": Format.SQLITE,
    ".sqlite3": Format.SQLITE,
    ".db": Format.SQLITE,
}


@dataclass(frozen=True)
class SourceStamp:
    size: int
    mtime_ns: int
    evidence: str
    present: bool
    error: str | None
    issue_count: int


def default_database() -> Path:
    configured = os.environ.get("RAGA_ANALYSIS_DATABASE")
    if configured:
        return Path(configured).expanduser().absolute()
    common = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=Path(__file__).resolve().parents[2],
        text=True,
    ).strip()
    return Path(common).parent / "runs" / "analysis.sqlite3"


def _paths(root: Path, database: Path) -> Iterator[Path]:
    if root.is_symlink():
        raise ValueError("analysis roots cannot be symlinks")
    if root.is_file():
        if root != database and root.suffix in _FORMATS:
            yield root
        return
    for parent, directories, files in os.walk(root):
        directories[:] = sorted(
            name
            for name in directories
            if name not in _SKIP and not (Path(parent) / name).is_symlink()
        )
        for name in sorted(files):
            path = Path(parent) / name
            if (
                not name.startswith(".")
                and path.suffix in _FORMATS
                and not path.is_symlink()
                and path != database
            ):
                yield path


def _evidence(path: Path, root: Path) -> Evidence:
    for parent in path.parents:
        if not parent.is_relative_to(root if root.is_dir() else root.parent):
            break
        if (parent / "offline.json").is_file():
            return Evidence.MOCK
        plan = parent / "plan.json"
        if plan.is_file():
            try:
                value = json.loads(plan.read_bytes())
                execution = value.get("execution") if isinstance(value, dict) else None
                if execution == "offline_mock":
                    return Evidence.MOCK
                if execution in ("provider", "local_baseline"):
                    return Evidence.FRESH
            except ValueError, OSError:
                pass
        route = parent / "route.json"
        if route.is_file():
            try:
                value = json.loads(route.read_bytes())
                if (
                    isinstance(value, dict)
                    and value.get("permit_audio_transfer") is True
                ):
                    return Evidence.FRESH
            except ValueError, OSError:
                pass
    return Evidence.UNKNOWN


def _store(db: Connection, path: str, version: str, entries: tuple[Entry, ...]) -> None:
    digests = [hashlib.sha256(entry.payload.encode()).hexdigest() for entry in entries]
    db.execute(
        insert(DocumentRecord).on_conflict_do_nothing(),
        [
            dict(sha256=digest, payload=entry.payload)
            for entry, digest in zip(entries, digests, strict=True)
        ],
    )
    db.execute(
        insert(EntryRecord).on_conflict_do_nothing(),
        [
            dict(
                path=path,
                version=version,
                locator=entry.locator,
                document=digest,
                evidence=entry.evidence,
                error=entry.error,
            )
            for entry, digest in zip(entries, digests, strict=True)
        ],
    )


def _index_file(db: Connection, path: Path, root: Path, evidence: Evidence) -> int:
    before = _fingerprint(path)
    format = _FORMATS[path.suffix]
    values = dict(
        path=str(path),
        root=str(root),
        format=format,
        size=before[0],
        mtime_ns=before[1],
        evidence=evidence,
        present=True,
        error=None,
        issue_count=0,
    )
    db.execute(
        insert(SourceRecord)
        .values(**values)
        .on_conflict_do_update(
            index_elements=[SourceRecord.path],
            set_=values,
        )
    )
    with db.begin_nested():
        if format == Format.SQLITE:
            entries = tuple(sqlite_entries(path))
            hasher = hashlib.sha256()
            for entry in entries:
                hasher.update(
                    entry.locator.encode() + b"\0" + entry.payload.encode() + b"\0"
                )
            digest = hasher.hexdigest()
        else:
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            entries = parse_entries(raw, format)
        issue_count = 0
        for batch in batched(entries, 500, strict=False):
            issue_count += sum(entry.error is not None for entry in batch)
            _store(db, str(path), digest, batch)
        if before != _fingerprint(path):
            raise ValueError("file changed during indexing; retry on next scan")
        db.execute(
            sa.update(SourceRecord)
            .where(SourceRecord.path == str(path))
            .values(sha256=digest, issue_count=issue_count)
        )
    return issue_count


def _fingerprint(path: Path) -> tuple[int, int]:
    stat = path.stat()
    wal = path.with_name(path.name + "-wal")
    if path.suffix in (".sqlite", ".sqlite3", ".db") and wal.exists():
        journal = wal.stat()
        return stat.st_size + journal.st_size, max(
            stat.st_mtime_ns, journal.st_mtime_ns
        )
    return stat.st_size, stat.st_mtime_ns


def refresh(
    roots: tuple[Path, ...], database: Path | None = None, *, verify: bool = False
) -> ScanReport:
    database = (database or default_database()).expanduser().absolute()
    if database.is_symlink():
        raise ValueError("analysis database cannot be a symlink")
    if any(root.expanduser().is_symlink() for root in roots):
        raise ValueError("analysis roots cannot be symlinks")
    database = database.resolve()
    roots = tuple(root.expanduser().resolve() for root in roots)
    if not roots:
        raise ValueError("at least one result root is required")
    if any(database == root for root in roots):
        raise ValueError("analysis database cannot be an input")
    engine = database_engine(database)
    scanned = indexed = unchanged = errors = missing_count = 0
    try:
        for root in roots:
            if not root.exists():
                raise FileNotFoundError(root)
            seen = set()
            evidence_cache: dict[Path, Evidence] = {}
            with engine.connect() as db:
                stamps = {
                    row.path: SourceStamp(
                        row.size,
                        row.mtime_ns,
                        row.evidence,
                        row.present,
                        row.error,
                        row.issue_count,
                    )
                    for row in db.execute(
                        sa.select(SourceRecord).where(
                            sa.or_(
                                SourceRecord.path == str(root),
                                SourceRecord.path.startswith(
                                    str(root) + os.sep, autoescape=True
                                ),
                            )
                        )
                    )
                }
            for path in _paths(root, database):
                seen.add(str(path))
                scanned += 1
                evidence = evidence_cache.get(path.parent)
                if evidence is None:
                    evidence = _evidence(path, root)
                    evidence_cache[path.parent] = evidence
                previous = stamps.get(str(path))
                if (
                    previous
                    and not verify
                    and previous.present
                    and previous.error is None
                    and (previous.size, previous.mtime_ns, previous.evidence)
                    == (*_fingerprint(path), evidence)
                ):
                    unchanged += 1
                    errors += int(previous.issue_count > 0)
                    continue
                with engine.begin() as db:
                    db.exec_driver_sql("PRAGMA foreign_keys=ON")
                    db.exec_driver_sql("BEGIN IMMEDIATE")
                    try:
                        errors += int(_index_file(db, path, root, evidence) > 0)
                        indexed += 1
                    except (
                        ValueError,
                        OSError,
                        sqlite3.Error,
                        UnicodeError,
                        csv.Error,
                    ) as exc:
                        errors += 1
                        db.execute(
                            sa.update(SourceRecord)
                            .where(SourceRecord.path == str(path))
                            .values(error=f"{type(exc).__name__}: {exc}")
                        )
            with engine.begin() as db:
                rows = db.execute(
                    sa.select(SourceRecord.path).where(
                        sa.or_(
                            SourceRecord.path == str(root),
                            SourceRecord.path.startswith(
                                str(root) + os.sep, autoescape=True
                            ),
                        ),
                        SourceRecord.present,
                    )
                ).scalars()
                missing = set(rows) - seen
                if missing:
                    db.execute(
                        sa.update(SourceRecord)
                        .where(SourceRecord.path.in_(missing))
                        .values(present=False)
                    )
                    missing_count += len(missing)
        return ScanReport(
            scanned=scanned,
            indexed=indexed,
            unchanged=unchanged,
            errors=errors,
            missing=missing_count,
        )
    finally:
        engine.dispose()


def index_run(root: Path) -> None:
    try:
        result = refresh((root,))
        if result.errors:
            warnings.warn(
                f"Analysis index has {result.errors} errors; inspect index_errors in {default_database()}. Raw results are saved.",
                RuntimeWarning,
                stacklevel=2,
            )
    except (ValueError, OSError, SQLAlchemyError) as exc:
        warnings.warn(
            f"Analysis indexing failed: {exc}. Raw results are saved; rerun python -m evals.analysis refresh.",
            RuntimeWarning,
            stacklevel=2,
        )
