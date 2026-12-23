import argparse
import json
import os
from pathlib import Path

import uvicorn

from runner.arrangement.schemas import ModelConfig

from .api import create_app
from .catalog import available_models
from .database import check_database
from .files import read_regular
from .jobs import Jobs
from .launch import personal_directory
from .parsers import parse_configuration, parse_worker_settings
from .schemas import WorkerSettings
from .store import Conflict, CorruptLibrary, Library, NotFound


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m studio")
    parser.add_argument(
        "--data-dir", type=Path, help="Outside Git; default RAGA_DATA_DIR/~/.raga"
    )
    commands = parser.add_subparsers(dest="command")
    parser.set_defaults(command="start", port=8000, generation_config=None, model=None)
    start = commands.add_parser(
        "start", help="Open your persistent song library with imports enabled (default)"
    )
    start.add_argument("--port", type=int, default=8000)
    worker = start.add_mutually_exclusive_group()
    worker.add_argument(
        "--model", help="Enable real generation with one OpenRouter model ID"
    )
    worker.add_argument("--generation-config", type=Path, help="Worker settings JSON")
    demo = commands.add_parser(
        "demo",
        help="Isolated synthetic library and simulated generation; no credentials",
    )
    demo.add_argument(
        "--port", type=int, default=8135, help="Use 0 for an OS-assigned port"
    )
    demo.add_argument("--empty", action="store_true", help="Start without sample songs")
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
        if arguments.command in ("start", "serve", "demo"):
            minimum_port = 0 if arguments.command == "demo" else 1
            if not minimum_port <= arguments.port <= 65535:
                parser.error(f"Port must be between {minimum_port} and 65535")
            if arguments.command == "demo":
                from scripts.studio_browser import run_demo

                run_demo(arguments.data_dir, not arguments.empty, arguments.port)
                return
            directory = personal_directory(arguments.data_dir)
            generation = None
            if arguments.generation_config:
                generation = parse_worker_settings(
                    read_regular(arguments.generation_config, 16384)
                )
            elif arguments.model:
                generation = WorkerSettings(
                    models=[ModelConfig(model_id=arguments.model)]
                )
            elif arguments.command == "start" and os.environ.get("OPENROUTER_API_KEY"):
                try:
                    generation = WorkerSettings(models=available_models())
                except (OSError, ValueError) as exc:
                    print(f"Generation catalog unavailable: {exc}", flush=True)
            if generation is not None and not os.environ.get("OPENROUTER_API_KEY"):
                parser.error("Set OPENROUTER_API_KEY before enabling remote generation")
            web = arguments.command == "start" or arguments.web
            print(f"Personal library: {directory}", flush=True)
            print(f"Open http://127.0.0.1:{arguments.port}", flush=True)
            if arguments.command == "start" and generation is None:
                print(
                    "Imports and saved playback are enabled. For real generation, "
                    "use studio start --model MODEL_ID or --generation-config FILE "
                    "with OPENROUTER_API_KEY set.",
                    flush=True,
                )
            uvicorn.run(
                create_app(
                    directory,
                    allow_imports=arguments.command == "start"
                    or arguments.allow_imports,
                    web=web,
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
