import io
import json
import struct
import wave

import pytest

from evals.enums import ExecutionKind
from evals.schemas import ModelRoute


@pytest.fixture(autouse=True)
def experiment_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGA_EXPERIMENT_REGISTRY", str(tmp_path / "registry"))
    monkeypatch.setenv("RAGA_ANALYSIS_DATABASE", str(tmp_path / "analysis.sqlite3"))


@pytest.fixture
def pilot(tmp_path):
    from evals.experiment_plan import sha256
    from evals.pilot import create_pilot_plan

    dataset = tmp_path / "dataset"
    outputs = tmp_path / "outputs"
    dataset.mkdir()
    outputs.mkdir()
    cases = []
    prompts = {}
    for index, recording in enumerate(("0004", "0005", "1005", "1006", "2006", "2007")):
        pcm = struct.pack("<16h", *(index * 100 + value for value in range(16)))
        stream = io.BytesIO()
        with wave.open(stream, "wb") as audio:
            audio.setparams((1, 2, 16, 0, "NONE", "not compressed"))
            audio.writeframes(pcm)
        wav = stream.getvalue()
        (dataset / f"{recording}.wav").write_bytes(wav)
        reference = json.dumps(
            {
                "v": 1,
                "task": "chords",
                "events": [{"start": 0, "end": 1, "chord": "A:maj"}],
            }
        ).encode()
        (dataset / f"private-{recording}.json").write_bytes(reference)
        cases.append(
            {
                "id": f"{index + 1:032x}",
                "recording_id": recording,
                "group_id": recording,
                "split": "development" if index < 5 else "held_out",
                "source_path": f"{recording}.wav",
                "source_sha256": sha256(wav),
                "crop": {"start_frame": 0, "end_frame": 16},
                "task": "chords",
                "prepared_pcm_sha256": sha256(pcm),
                "references": [
                    {
                        "id": f"private-label-{recording}",
                        "path": f"private-{recording}.json",
                        "sha256": sha256(reference),
                    }
                ],
            }
        )
        prompts[f"a{index:02}"] = {
            "recording": recording,
            "wav_sha256": sha256(wav),
            "prompts": {
                arm: f"Transcribe the synthetic clip, condition {arm}."
                for arm in "ATLFWSM"
            },
        }
    (dataset / "manifest.json").write_text(
        json.dumps(
            {
                "v": 1,
                "dataset": "AAM",
                "release": "synthetic",
                "manifest_version": "test",
                "provenance": "synthetic",
                "usage_rights": "synthetic",
                "preprocessing_version": 1,
                "cases": cases,
            }
        )
    )
    (outputs / "pilot-prompts.json").write_text(json.dumps(prompts))
    (outputs / "selection.jsonl").write_text(
        '{"recording":"0300","split":"main"}\n{"recording":"0301","split":"confirmation"}\n'
    )
    plan = create_pilot_plan(
        outputs,
        dataset,
        route=ModelRoute(model="mock-model", provider="mock-provider"),
        execution=ExecutionKind.OFFLINE_MOCK,
    )
    return plan, outputs, dataset
