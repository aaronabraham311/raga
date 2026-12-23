import argparse
import json
import os
from pathlib import Path

import uvicorn

from .api import create_app
from .database import check_database
from .files import read_regular
from .jobs import Jobs
from .parsers import parse_configuration, parse_worker_settings
from .store import Conflict, CorruptLibrary, Library, NotFound


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m studio")
    parser.add_argument(
        "--data-dir", type=Path, help="Outside Git; default RAGA_DATA_DIR/~/.raga"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser(
        "serve", help="Local library API (read-only by default)"
    )
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument(
        "--allow-imports",
        action="store_true",
        help="Enable local audio and bundle uploads",
    )
    serve.add_argument(
        "--web", action="store_true", help="Serve the built client/out app"
    )
    serve.add_argument(
        "--generation-config",
        type=Path,
        help="Enable one local worker using a JSON model allowlist; remote processing starts only on explicit job submission",
    )
    import_song_version = commands.add_parser(
        "import-song-version", help="Import a RAG-30 accepted bundle"
    )
    import_song_version.add_argument("--audio", type=Path, required=True)
    import_song_version.add_argument("--bundle", type=Path, required=True)
    import_song_version.add_argument("--title", required=True)
    import_song_version.add_argument("--configuration", type=Path)
    import_song_version.add_argument("--new-version", action="store_true")
    export = commands.add_parser(
        "export-song", help="Export an allowlisted portable ZIP"
    )
    export.add_argument("song_id")
    export.add_argument("destination", type=Path)
    delete = commands.add_parser(
        "delete-song", help="Delete one local library song and its versions"
    )
    delete.add_argument("song_id")
    commands.add_parser("list", help="List local library songs")
    commands.add_parser("migrate", help="Apply committed Alembic migrations")
    commands.add_parser("db-check", help="Check schema against the ORM models")
    reconcile = commands.add_parser(
        "reconcile-job",
        help="Record a model charge verified by the operator; never reruns a job",
    )
    reconcile.add_argument("job_id")
    reconcile.add_argument("--cost-usd", type=float, required=True)
    arguments = parser.parse_args()
    try:
        if arguments.command == "serve":
            if not 1 <= arguments.port <= 65535:
                parser.error("Port must be between 1 and 65535")
            generation = (
                parse_worker_settings(read_regular(arguments.generation_config, 16384))
                if arguments.generation_config
                else None
            )
            if generation is not None and not os.environ.get("OPENROUTER_API_KEY"):
                parser.error("Set OPENROUTER_API_KEY before enabling remote generation")
            uvicorn.run(
                create_app(
                    arguments.data_dir,
                    allow_imports=arguments.allow_imports,
                    web=arguments.web,
                    port=arguments.port,
                    generation=generation,
                ),
                host="127.0.0.1",
                port=arguments.port,
                proxy_headers=False,
                timeout_graceful_shutdown=5 if generation else None,
            )
            return
        library = Library(arguments.data_dir)
        if arguments.command == "reconcile-job":
            Jobs(library).reconcile(arguments.job_id, arguments.cost_usd)
            print("Recorded verified model charge; job was not restarted")
        elif arguments.command == "migrate":
            print("Library migrations applied")
        elif arguments.command == "db-check":
            check_database(library.engine)
            print("Library schema matches ORM models")
        elif arguments.command == "import-song-version":
            configuration = (
                parse_configuration(read_regular(arguments.configuration, 16384))
                if arguments.configuration
                else None
            )
            receipt = library.import_song_version(
                arguments.audio,
                arguments.bundle,
                arguments.title,
                configuration=configuration,
                new_version=arguments.new_version,
            )
            print(receipt.model_dump_json(indent=2))
        elif arguments.command == "export-song":
            library.export_song(arguments.song_id, arguments.destination)
            print("Exported song")
        elif arguments.command == "delete-song":
            library.delete_song(arguments.song_id)
            print("Deleted song")
        else:
            print(
                json.dumps(
                    [song.model_dump() for song in library.list_songs()], indent=2
                )
            )
    except (OSError, ValueError, NotFound, CorruptLibrary, Conflict) as exc:
        parser.exit(1, f"Library operation failed: {exc}\n")


if __name__ == "__main__":
    main()
