import argparse
import json
from pathlib import Path

from evals.archive.enums import EvidenceKind
from evals.archive.index import export_trials, materialize_program, rebuild_index
from evals.archive.store import (
    capture_experiment,
    capture_queue,
    import_legacy_snapshot,
    load_snapshots,
    restore_archive,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Archive and rebuild private experiment evidence offline."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("capture")
    capture.add_argument("source", type=Path)
    capture.add_argument("archive", type=Path)
    capture.add_argument(
        "--kind", type=EvidenceKind, choices=tuple(EvidenceKind), required=True
    )
    queue = commands.add_parser(
        "capture-queue",
        help="Capture the queue ledger, policies and all experiment evidence.",
    )
    queue.add_argument("source", type=Path)
    queue.add_argument("archive", type=Path)
    queue.add_argument(
        "--kind", type=EvidenceKind, choices=tuple(EvidenceKind), required=True
    )
    legacy = commands.add_parser("import-legacy")
    legacy.add_argument("source", type=Path)
    legacy.add_argument("archive", type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("archive", type=Path)
    rebuild = commands.add_parser("rebuild")
    rebuild.add_argument("archive", type=Path)
    rebuild.add_argument("database", type=Path)
    restore = commands.add_parser("restore")
    restore.add_argument("archive", type=Path)
    restore.add_argument("destination", type=Path)
    export = commands.add_parser("export")
    export.add_argument("database", type=Path)
    export.add_argument("destination", type=Path)
    export.add_argument("--include-mocks", action="store_true")
    program = commands.add_parser(
        "program", help="Restore program files without executing them."
    )
    program.add_argument("archive", type=Path)
    program.add_argument("attempt_id")
    program.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.command == "capture":
        result = capture_experiment(args.source, args.archive, args.kind)
        print(result.model_dump_json(indent=2))
    elif args.command == "capture-queue":
        print(
            capture_queue(args.source, args.archive, args.kind).model_dump_json(
                indent=2
            )
        )
    elif args.command == "import-legacy":
        result = import_legacy_snapshot(args.source, args.archive)
        print(result.model_dump_json(indent=2))
    elif args.command == "verify":
        snapshots = load_snapshots(args.archive)
        print(json.dumps({"snapshot_ids": [item[0] for item in snapshots]}))
    elif args.command == "rebuild":
        print(rebuild_index(args.archive, args.database).model_dump_json(indent=2))
    elif args.command == "restore":
        print(
            json.dumps(
                {"snapshot_ids": restore_archive(args.archive, args.destination)}
            )
        )
    elif args.command == "program":
        print(
            materialize_program(
                args.archive, args.attempt_id, args.destination
            ).model_dump_json(indent=2)
        )
    else:
        print(
            export_trials(
                args.database, args.destination, include_mocks=args.include_mocks
            ).model_dump_json(indent=2)
        )


if __name__ == "__main__":
    main()
