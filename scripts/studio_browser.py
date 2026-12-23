import tempfile
from pathlib import Path
from uuid import uuid4

import numpy as np
import uvicorn
from scipy.io import wavfile

from runner.arrangement.performance import publish_result
from runner.arrangement.schemas import ModelConfig, PerformanceSubmission
from studio.api import create_app
from studio.enums import ArtifactKind, JobStatus
from studio.schemas import Job, JobRequest
from studio.store import Library, NotFound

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


class FixtureJobs:
    """Offline Playwright substitute. Never loads credentials or dispatches inference."""

    models = [
        ModelConfig(model_id="fixture/acoustic"),
        ModelConfig(model_id="fixture/slow"),
    ]

    def __init__(self, library: Library):
        self.library = library
        self.jobs: dict[str, Job] = {}
        self.versions: dict[str, str] = {}

    def submit(self, song_id: str, submission: JobRequest) -> Job:
        job = Job(id=uuid4().hex, song_id=song_id, status=JobStatus.QUEUED)
        self.jobs[job.id] = job
        if submission.model == self.models[0]:
            song = self.library.get_song(song_id)
            if song.versions:
                source = self.library.song_version_artifact(
                    song.versions[-1].id, ArtifactKind.SOURCE
                )
                receipt = self.library.import_song_version(
                    source, self.library.root.parent / "0", song.title, new_version=True
                )
                self.versions[job.id] = receipt.song_version_id
        return job

    def get(self, job_id: str) -> Job:
        if job_id not in self.jobs:
            raise NotFound
        job = self.jobs[job_id]
        if job.status == JobStatus.QUEUED:
            self.jobs[job_id] = job.model_copy(update={"status": JobStatus.RUNNING})
        elif job.status == JobStatus.RUNNING and job_id in self.versions:
            self.jobs[job_id] = job.model_copy(
                update={
                    "status": JobStatus.COMPLETED,
                    "song_version_id": self.versions[job_id],
                }
            )
        return job

    def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        self.jobs[job_id] = job.model_copy(update={"status": JobStatus.CANCELLED})
        return self.jobs[job_id]


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        library = Library(root / "library")
        try:
            seed(library, root)
            app = create_app(
                library.root,
                web=True,
                allow_imports=True,
                jobs=FixtureJobs(library),
                port=PORT,
            )
            uvicorn.run(
                app,
                host="127.0.0.1",
                port=PORT,
                proxy_headers=False,
                log_level="warning",
            )
        finally:
            library.close()


if __name__ == "__main__":
    main()
