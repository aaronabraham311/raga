import json
from types import SimpleNamespace

import numpy as np
import pytest
from arrangement.autonomous import act, decode_action, follow
from scipy.io import wavfile


def test_only_first_action_is_executable():
    head, body = decode_action(
        '{"action":"run_python"}\n```python\nprint(1)\n```\n'
        'Tool result:\n1\n{"action":"run_python"}\n```python\nprint(2)\n```'
    )
    assert head["action"] == "run_python"
    assert body == "print(1)"
    with pytest.raises(ValueError):
        decode_action('{"action":"noop"}')


def test_playback_integrity_and_private_paths(tmp_path):
    workspace = tmp_path / "studio"
    workspace.mkdir()
    wavfile.write(workspace / "clip.wav", 22050, np.ones(22050, dtype=np.int16))
    trace: dict = {"turn": 0}
    studio = SimpleNamespace(
        workspace=workspace,
        run=lambda code, timeout_seconds: SimpleNamespace(
            returncode=0, stdout="/Users/private/work/song.wav"
        ),
    )
    act(
        studio,
        tmp_path,
        trace,
        3,
        tmp_path / "output.wav",
        '{"action":"run_python","listen":["clip.wav",0,0.5]}\n```python\nprint(1)\n```',
    )
    assert trace["seconds"] == 0.5
    prompt, wav = follow(3, [trace], tmp_path)
    assert "/Users/" not in prompt
    assert wav.startswith(b"RIFF")
    (tmp_path / "0.wav").write_bytes(b"modified")
    with pytest.raises(ValueError, match="packet"):
        follow(3, [trace], tmp_path)


def test_python_error_is_not_replaced_by_playback_error(tmp_path):
    studio = SimpleNamespace(
        workspace=tmp_path,
        run=lambda code, timeout_seconds: SimpleNamespace(
            returncode=1, stdout="NameError: x"
        ),
    )
    trace: dict = {"turn": 0}
    act(
        studio,
        tmp_path,
        trace,
        10,
        tmp_path / "take.wav",
        '{"action":"run_python","listen":["missing.wav",0,5]}\n```python\nx\n```',
    )
    assert "Python exit 1" in trace["error"]
    assert "NameError" in trace["output"]
    assert "packet" not in trace


def test_valid_event_submission(tmp_path):
    workspace = tmp_path / "studio"
    workspace.mkdir()
    (workspace / "part.json").write_text(
        json.dumps(
            dict(
                capo=0, guide="Em", events=[[i / 10, 1, 0, 0.1, 0.5] for i in range(10)]
            )
        )
    )
    trace: dict = {"turn": 0}
    doc = act(
        SimpleNamespace(workspace=workspace),
        tmp_path,
        trace,
        1,
        tmp_path / "out.wav",
        '{"action":"submit","path":"part.json"}',
    )
    assert trace["submitted"] == "part.json"
    assert len(doc["events"]) == 10
    assert (tmp_path / "out.wav").is_file()


def test_uniform_session_budget_and_playback(tmp_path):
    from arrangement.autonomous import MAX_ACTIONS, MAX_OUTPUT_TOKENS, run_session

    workspace = tmp_path / "work"
    workspace.mkdir()
    wavfile.write(workspace / "song.wav", 8000, np.zeros(8000, dtype=np.int16))
    (workspace / "take.json").write_text(
        json.dumps(
            dict(guide="Em", events=[[i / 10, 1, 0, 0.1, 0.5] for i in range(10)])
        )
    )
    studio = SimpleNamespace(workspace=workspace)
    folder = tmp_path / "trace"
    calls = []

    def request(prompt, packet, limit):
        assert f"{MAX_ACTIONS - len(calls)} actions left" in prompt
        assert "8000 Hz" in prompt and "1.5 GiB" in prompt
        assert limit == MAX_OUTPUT_TOKENS
        calls.append(packet)
        if len(calls) == 1:
            return '{"action":"listen","path":"song.wav","duration":1}'
        return '{"action":"submit","path":"take.json"}'

    with pytest.raises(ValueError, match="outside"):
        run_session(studio, workspace / "trace", request)
    doc = run_session(studio, folder, request)
    assert calls == [None, (folder / "0.wav").read_bytes()]
    assert (folder / "guitar.wav").is_file()
    assert json.loads((folder / "part.json").read_text()) == doc
    history = [
        json.loads(line) for line in (folder / "history.jsonl").read_text().splitlines()
    ]
    assert history[-1]["submitted"] == "take.json"
    with pytest.raises(ValueError, match="closed"):
        follow(1, history, folder)
    with pytest.raises(FileExistsError):
        run_session(studio, folder, request)
    assert len(calls) == 2


def test_header_only_playback_is_bounded(tmp_path):
    workspace = tmp_path / "studio"
    workspace.mkdir()
    wavfile.write(workspace / "song.wav", 8000, np.ones(8000 * 30, dtype=np.int16))
    trace: dict = {"turn": 0}
    act(
        SimpleNamespace(workspace=workspace),
        tmp_path,
        trace,
        30,
        tmp_path / "out.wav",
        '{"action":"run_python","listen":["song.wav",0,30]}}',
    )
    assert trace["action"] == "listen"
    assert trace["requested_duration"] == 30
    assert trace["play"] == ["song.wav", 0, 25]
    assert trace["seconds"] == 25
    with pytest.raises(ValueError, match="Include Python"):
        decode_action(
            '{"action":"run_python","listen":["song.wav",0,10],"submit":"foo.json"}'
        )


def test_python_program_accepts_model_wrappers():
    from arrangement.autonomous import python_program

    for text in [
        "Working now.```python\nprint(1)\n```\nprint(2)",
        "<tool_call>\n<function=run_python>\n<parameter=code>\nprint(1)\n</parameter>\n</function>\n</tool_call>",
        "run_python\nprint(1)",
        "python\nprint(1)",
    ]:
        assert python_program(text) == "print(1)"
    other = "<tool_call><function=other><parameter=code>print(1)</parameter></function></tool_call>"
    assert python_program(other) == other
