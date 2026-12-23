import argparse
import socket
import tempfile
from functools import partial
from pathlib import Path
from unittest.mock import patch

import numpy as np
import uvicorn
from scipy.io import wavfile

from runner.arrangement.performance import publish_result
from runner.arrangement.schemas import (
    PerformanceChord,
    PerformanceMeasure,
    PerformanceSection,
    PerformanceSubmission,
)
from scripts.studio_worker_fixture import MODEL_CONFIGS, fixture_catalog, fixture_job
from studio.api import create_app
from studio.launch import client_directory, demo_directory
from studio.schemas import WorkerSettings
from studio.store import Library
from studio.worker import GenerationWorker

PORT = 8135
DURATION = 16
TITLES = (
    "Dusk on the Ghats",
    "Paper Boats",
    "Malabar Rain",
    "Kochi Nights",
    "First Light",
    "Sea Glass",
    "Night Train",
    "Still Water",
)


PROGRESSION = (
    (0, 2, "Am", "Bm", (-1, 0, 2, 2, 1, 0), (0, 0, 2, 3, 1, 0)),
    (2, 3, "C", "D", (-1, 3, 2, 0, 1, 0), (0, 3, 2, 0, 1, 0)),
    (3, 4, "G", "A", (3, 2, 0, 0, 0, 3), (3, 2, 0, 0, 0, 4)),
    (4, 6, "Em", "F#m", (0, 2, 2, 0, 0, 0), (0, 2, 3, 0, 0, 0)),
    (6, 8, "Am", "Bm", (-1, 0, 2, 2, 1, 0), (0, 0, 2, 3, 1, 0)),
    (8, 10, "C", "D", (-1, 3, 2, 0, 1, 0), (0, 3, 2, 0, 1, 0)),
    (10, 12, "G", "A", (3, 2, 0, 0, 3, 3), (2, 1, 0, 0, 3, 4)),
    (12, 14, "Em", "F#m", (0, 2, 2, 0, 0, 0), (0, 2, 3, 0, 0, 0)),
    (14, 16, "Am", "Bm", (-1, 0, 2, 2, 1, 0), (0, 0, 2, 3, 1, 0)),
)


def seed(library: Library, root: Path) -> None:
    """Synthetic recordings and performances only. Exercise the real importer."""
    for capo in (0, 2):
        part = PerformanceSubmission(
            capo=capo,
            guide=(
                "Let the bass ring as you pick the top strings. Leave space at the end of each phrase."
                if capo
                else "Pick softly with your thumb. Let the open strings ring."
            ),
            chords=[
                PerformanceChord(
                    start=start,
                    end=end,
                    chord=concert if capo else shape,
                    frets=list(frets),
                    fingers=list(fingers),
                )
                for start, end, shape, concert, frets, fingers in PROGRESSION
            ],
            sections=[
                PerformanceSection(start=0, end=8, name="Verse"),
                PerformanceSection(start=8, end=16, name="Refrain"),
            ],
            events=[
                (step * 0.5, string, fret + capo, length, 0.62)
                for start, end, _, _, frets, _ in PROGRESSION
                for step in range(start * 2, end * 2)
                if step % 8 < 7
                for string, length in (
                    [(5, 1.6), (2, 0.8)]
                    if step % 8 == 0
                    else [(3, 0.65), (1, 0.4)]
                    if step % 2
                    else [(4, 0.75), (2, 0.6)]
                )
                if (fret := frets[6 - string]) >= 0
            ],
            measures=[
                PerformanceMeasure(
                    start=start, end=end, numerator=numerator, denominator=denominator
                )
                for start, end, numerator, denominator in (
                    (0.5, 2.0, 3, 4),
                    (2.0, 4.0, 4, 4),
                    (4.0, 5.75, 7, 8),
                    (5.75, 8.0, 4, 4),
                    (8.5, 10.0, 3, 4),
                    (10.0, 12.0, 4, 4),
                    (12.0, 14.0, 4, 4),
                    (14.0, 15.5, 3, 4),
                )
            ],
        )
        if not (root / str(capo)).exists():
            publish_result(part.model_dump_json().encode(), DURATION, root / str(capo))

    t = np.arange(22050 * DURATION) / 22050
    for n, title in enumerate(reversed(TITLES)):
        melody = np.array([0, 3, 7, 12, 10, 7, 5, 3])
        frequency = 220 * 2 ** ((melody[(t * 2).astype(int) % 8] + n) / 12)
        samples = (
            6000
            * np.sin(2 * np.pi * frequency * (t % 0.5))
            * np.sin(np.pi * (t % 0.5) * 2) ** 2
        )
        source = root / f"{n}.wav"
        wavfile.write(source, 22050, samples.astype(np.int16))
        library.import_song_version(source, root / "0", title)
        if title in (TITLES[0], TITLES[5]):
            library.import_song_version(source, root / "2", title)


class OfflineWorker(GenerationWorker):
    offline_fixture = True


def serve(root: Path, seeded: bool, port: int = PORT):
    client_directory()
    root = demo_directory(root)
    library = Library(root / "library")
    try:
        if seeded:
            seed(library, root)
    finally:
        library.close()
    print(f"Demo environment: {root}", flush=True)
    settings = WorkerSettings(models=MODEL_CONFIGS)
    with (
        socket.socket() as listener,
        patch(
            "studio.api.GenerationWorker",
            partial(
                OfflineWorker,
                execute=partial(fixture_job, walkthrough=True),
                catalog_transport=fixture_catalog,
            ),
        ),
    ):
        fd = None
        if port == 0:
            listener.bind(("127.0.0.1", 0))
            listener.listen(128)
            port = listener.getsockname()[1]
            fd = listener.fileno()
        print(f"RAGA_FIXTURE_URL=http://127.0.0.1:{port}", flush=True)
        print(
            f"Open http://127.0.0.1:{port} · Simulated generation; no uploads or charges",
            flush=True,
        )
        uvicorn.run(
            create_app(
                root / "library",
                web=True,
                allow_imports=True,
                generation=settings,
                port=port,
            ),
            host="127.0.0.1",
            port=port,
            fd=fd,
            proxy_headers=False,
            timeout_graceful_shutdown=5,
            log_level="warning",
        )


def run_demo(directory: Path | None, seeded: bool = True, port: int = PORT) -> None:
    if directory is not None:
        serve(directory, seeded, port)
    else:
        with tempfile.TemporaryDirectory(prefix="raga-studio-demo-") as tmp:
            serve(Path(tmp), seeded, port)


def main():
    parser = argparse.ArgumentParser(
        description="Offline browser fixture: real worker and renderer; substituted provider and Modal studio"
    )
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--empty", action="store_true")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("Port must be between 0 and 65535")
    try:
        run_demo(args.data_dir, not args.empty, args.port)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Demo startup failed: {exc}\n")


if __name__ == "__main__":
    main()
