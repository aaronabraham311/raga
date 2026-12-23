import argparse
import tempfile
from functools import partial
from pathlib import Path
from unittest.mock import patch

import numpy as np
import uvicorn
from scipy.io import wavfile

from runner.arrangement.performance import publish_result
from runner.arrangement.schemas import (
    ModelConfig,
    PerformanceMeasure,
    PerformanceSubmission,
)
from scripts.studio_worker_fixture import MODELS, fixture_job
from studio.api import create_app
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
            events=[
                (step * 0.5, string, fret + capo, length, 0.62)
                for step in range(DURATION * 2)
                if step % 8 < 7
                for string, fret, length in (
                    [(5, 0, 1.6), (2, 1, 0.8)]
                    if step % 8 == 0
                    else [(3, 2, 0.65), (1, 0, 0.4)]
                    if step % 2
                    else [(4, 2, 0.75), (2, 1, 0.6)]
                )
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


def serve(root: Path, seeded: bool):
    library = Library(root / "library")
    if seeded:
        seed(library, root)
    library.close()
    settings = WorkerSettings(models=[ModelConfig(model_id=model) for model in MODELS])
    with patch(
        "studio.api.GenerationWorker",
        partial(OfflineWorker, execute=partial(fixture_job, walkthrough=True)),
    ):
        uvicorn.run(
            create_app(
                root / "library",
                web=True,
                allow_imports=True,
                generation=settings,
                port=PORT,
            ),
            host="127.0.0.1",
            port=PORT,
            proxy_headers=False,
            timeout_graceful_shutdown=5,
            log_level="warning",
        )


def main():
    parser = argparse.ArgumentParser(
        description="Offline browser fixture: real worker and renderer; substituted provider and Modal studio"
    )
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--empty", action="store_true")
    args = parser.parse_args()
    if args.data_dir:
        args.data_dir.mkdir(parents=True, exist_ok=True)
        serve(args.data_dir, not args.empty)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            serve(Path(tmp), not args.empty)


if __name__ == "__main__":
    main()
