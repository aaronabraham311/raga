import hashlib
import io
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from runner import arranger
from runner.arrangement.parsers import python_program
from runner.arrangement.prompts import prompt
from runner.arrangement.schemas import ArrangementConfig, ModelConfig
from runner.modal_sandbox import ModalSandbox
from scripts.sandbox_smoke import synthetic_wav

FIXTURES = Path(__file__).parent / "fixtures/arrangement_extraction"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())


@pytest.mark.parametrize(
    "case", MANIFEST["prompt_cases"], ids=lambda case: case["name"]
)
def test_captured_prompts_preserve_history_with_required_measures(case, tmp_path):
    if "packet_hex" in case:
        (tmp_path / "0.wav").write_bytes(bytes.fromhex(case["packet_hex"]))
    text, packet = prompt(
        case["duration"],
        case["history"],
        tmp_path,
        recording_format=case["recording_format"],
    )
    expected = json.loads((FIXTURES / case["expected_prompt"]).read_text())["prompt"]
    assert hashlib.sha256(expected.encode()).hexdigest() == case["prompt_sha256"]
    removed_offer = (
        " You may instead submit a chart using arrangement.score_render if preferred."
    )
    assert expected.count(removed_offer) == 1
    before, addition = text.split("\nInclude measures:", 1)
    measure_brief, after = addition.split("\n\nRecording ", 1)
    assert '"start": 1.2, "end": 3.2, "numerator": 4, "denominator": 4' in measure_brief
    assert (
        "Every accepted performance requires at least one timed measure"
        in measure_brief
    )
    assert "ordered, non-overlapping and within the recording" in measure_brief
    assert "do not substitute an arbitrary constant-tempo grid" in measure_brief
    original = expected.replace(removed_offer, "", 1)
    current = before + "\nRecording " + after
    if case["history"]:
        assert current.startswith(original.split("Session notes:\n", 1)[0])
        assert current.endswith(
            "Session continues at turn "
            + original.rsplit("Session continues at turn ", 1)[1]
        )
        for row in case["history"]:
            assert arranger.clean(row.get("code", "")) in current
            assert arranger.clean(row.get("output", "")) in current
    else:
        assert current == original
    assert (hashlib.sha256(packet).hexdigest() if packet else None) == case[
        "attached_sha256"
    ]


def test_configured_prompt_limits_and_session_closure(tmp_path):
    config = ArrangementConfig(
        max_actions=7, command_timeout_seconds=30, memory_limit_mib=2048
    )
    text, _ = prompt(10, [], tmp_path, config=config)
    assert "7 actions left" in text
    assert "30 seconds and 2 GiB" in text
    assert "interpreter persists" in text and "fresh Python interpreter" not in text
    history: list[dict[str, Any]] = [
        dict(turn=i, code="pass", output="", action="run_python") for i in range(6)
    ]
    assert (
        "Submit your best complete part now."
        in prompt(10, history, tmp_path, config=config)[0]
    )
    with pytest.raises(ValueError, match="closed"):
        prompt(10, history + [dict(turn=6)], tmp_path, config=config)
    with pytest.raises(ValueError, match="closed"):
        prompt(10, [dict(submitted="part.json")], tmp_path)


def test_bounded_history_and_changed_playback(tmp_path):
    history: list[dict[str, Any]] = [
        dict(
            turn=i,
            code="code line\n" * 2500,
            output="result line\n" * 3000,
            action="run_python",
            note="note",
        )
        for i in range(10)
    ]
    text, packet = prompt(10, history, tmp_path)
    assert packet is None and "History shortened" in text
    assert len(text.encode()) < 48000
    assert "Turn 9 code:" in text and "Turn 8 code:" not in text
    assert "Middle of this turn omitted" in text
    history[-1].update(packet="changed", play=["song.wav", 0, 1])
    (tmp_path / "9.wav").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Listening packet changed"):
        prompt(10, history, tmp_path)


@pytest.mark.parametrize(
    "text",
    [
        "Working now.```python\nprint(1)\n```\nprint(2)",
        "<tool_call>\n<function=run_python>\n<parameter=code>\nprint(1)\n</parameter>\n</function>\n</tool_call>",
        "run_python\nprint(1)",
        "python\nprint(1)",
    ],
)
def test_response_wrapper_parity(text):
    assert python_program(text) == "print(1)"


def test_unknown_tool_wrapper_remains_plain_text():
    text = "<tool_call><function=other><parameter=code>print(1)</parameter></function></tool_call>"
    assert python_program(text) == text


@pytest.mark.parametrize(
    "values",
    [
        dict(max_actions=0),
        dict(max_actions=True),
        dict(max_output_tokens=-1),
        dict(command_timeout_seconds=0),
        dict(memory_limit_mib=-1),
        dict(cpu_limit=float("nan")),
        dict(lifetime_seconds=0),
        dict(unknown=1),
    ],
)
def test_invalid_operational_config(values):
    with pytest.raises(ValidationError):
        ArrangementConfig(**values)


def test_model_config_and_config_immutability():
    with pytest.raises(ValidationError):
        ModelConfig(model_id="")
    with pytest.raises(ValidationError):
        ModelConfig(model_id="test/model", provider="")
    config = ArrangementConfig()
    with pytest.raises(ValidationError):
        config.__setattr__("max_actions", 10)


def test_engine_applies_limits_to_requests_and_sandbox(tmp_path, monkeypatch):
    config = ArrangementConfig(
        max_actions=2,
        max_output_tokens=123,
        command_timeout_seconds=20,
        memory_limit_mib=1024,
        lifetime_seconds=200,
        cpu_limit=1.0,
        single_threaded=False,
    )

    class Sandbox:
        sandbox_id = "fake"
        image_revision = "fake-image"
        terminated = False

        def upload(self, *args):
            pass

        def terminate(self):
            self.terminated = True

    sandbox = Sandbox()

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            return 0, "", None

    calls = []

    def request(text, audio, tokens):
        calls.append((text, tokens))
        return "pass", "fake-receipt"

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    with patch.object(ModalSandbox, "create", return_value=sandbox) as create:
        with pytest.raises(RuntimeError, match="Action limit"):
            arranger.run_arrangement(
                synthetic_wav(),
                "selected",
                tmp_path / "attempt",
                request,
                config=config,
            )
    create.assert_called_once_with(
        persistent_python=True,
        command_timeout_seconds=20,
        memory_limit_mib=1024,
        single_threaded=False,
        lifetime_seconds=200,
        cpu_limit=1.0,
    )
    assert len(calls) == 2 and all(tokens == 123 for _, tokens in calls)
    assert "2 actions left" in calls[0][0] and "1 actions left" in calls[1][0]
    assert sandbox.terminated
    saved = json.loads((tmp_path / "attempt/session.json").read_text())
    assert saved["config"] == config.model_dump() and saved["actions"] == 2


def test_configured_modal_resources_preserve_legacy_defaults():
    with (
        patch("runner.modal_sandbox.modal.App.lookup"),
        patch("runner.modal_sandbox.modal.Image.debian_slim"),
        patch("runner.modal_sandbox.modal.Sandbox.create") as create,
    ):
        ModalSandbox.create(
            persistent_python=True,
            command_timeout_seconds=65,
            memory_limit_mib=1536,
            lifetime_seconds=1800,
            cpu_limit=1.0,
            single_threaded=True,
        )
    options = create.call_args.kwargs
    assert options["timeout"] == 1800 and options["cpu"] == (1.0, 1.0)
    assert options["memory"] == (1536, 1536)
    assert options["env"]["OPENBLAS_NUM_THREADS"] == "1"


def test_imports_and_archive_render_without_experiment_tree(tmp_path):
    # Only trusted synthetic programs run locally. No generated model code runs here.
    runtime_root = tmp_path / "application"
    shutil.copytree(
        Path(arranger.__file__).parent,
        runtime_root / "runner",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    with zipfile.ZipFile(io.BytesIO(arranger.studio_archive())) as archive:
        assert all(name.startswith("arrangement/") for name in archive.namelist())
        assert "arrangement/score_render.py" not in archive.namelist()
        archive.extractall(tmp_path / "studio")
    program = """
import ast, inspect, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from runner.arranger import run_arrangement, studio_archive
from runner.arrangement.model import OpenRouterPythonModel
from runner.arrangement.performance import submit_bytes
assert not any('experiments' in p for p in sys.path)
sys.path.insert(0, sys.argv[2])
from arrangement.free_render import render
from arrangement import picked_guitar
source = inspect.getsource(picked_guitar)
definitions = {node.name for node in ast.parse(source).body if isinstance(node, (ast.ClassDef, ast.FunctionDef))}
assert {"Guitar", "pluck"} <= definitions
assert inspect.getsource(picked_guitar.Guitar.render)
events = [[0, 1, 0, .2, .5]]
render(events, 1, 'sandbox.wav')
submit_bytes(json.dumps(dict(capo=0,guide='Synthetic',events=events,measures=[dict(start=0,end=1,numerator=4,denominator=4)])).encode(), 1, Path('host.wav'))
assert Path('host.wav').read_bytes() == Path('sandbox.wav').read_bytes()
print('independent imports, inspectable synthesis source and staged render match')
"""
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            program,
            str(runtime_root),
            str(tmp_path / "studio"),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert "staged render match" in result.stdout


def test_runtime_dependencies_are_available_without_dev_group():
    import tomllib

    config = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    dependencies = config["project"]["dependencies"]
    assert any(item.startswith("numpy") for item in dependencies)
    assert any(item.startswith("scipy") for item in dependencies)
