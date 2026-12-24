import argparse
import json
import signal
import threading
from pathlib import Path

from evals.analysis.index import default_database, refresh
from evals.analysis.parsers import parse_settings


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Consolidate local JSON, JSONL, CSV and SQLite results without changing raw files. Identical documents are shared; source revisions and unknown provenance remain explicit."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser(
        "refresh", help="Index configured roots or explicit paths offline."
    )
    scan.add_argument("roots", nargs="*", type=Path)
    scan.add_argument("--database", type=Path)
    scan.add_argument("--config", type=Path)
    scan.add_argument(
        "--verify", action="store_true", help="Read and hash even unchanged files."
    )
    watch = commands.add_parser(
        "watch",
        help="Refresh on startup and poll for new/changed results; SIGTERM stops cleanly.",
    )
    watch.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    settings = parse_settings(args.config) if args.config else None
    if args.command == "refresh":
        roots = tuple(args.roots) or (settings.roots if settings else (Path("runs"),))
        database = args.database or (
            settings.database if settings else default_database()
        )
        result = refresh(roots, database, verify=args.verify)
        print(result.model_dump_json(indent=2))
        if result.errors:
            raise SystemExit(1)
        return
    assert settings is not None
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    while not stopped.is_set():
        try:
            report = refresh(settings.roots, settings.database)
            print(report.model_dump_json(), flush=True)
        except Exception as exc:
            print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}), flush=True)
        stopped.wait(settings.interval_seconds)


if __name__ == "__main__":
    main()
