import os
import sys

import numpy as np
import pytest
from arrangement.python_studio import PythonStudio
from scipy.io import wavfile

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt only")


@pytest.fixture
def studio(tmp_path):
    audio = tmp_path / "audio.wav"
    wavfile.write(audio, 8000, np.zeros(8000, dtype=np.int16))
    return PythonStudio(tmp_path / "workspace", audio)


def run(studio, code, **kwargs):
    result = studio.run(code, **kwargs)
    if result.returncode == 125 and "macOS sandbox unavailable" in result.stdout:
        pytest.skip("macOS denies nested sandboxing")
    return result


def test_synthesis(studio, tmp_path):
    result = run(
        studio,
        """
import numpy as np
from scipy.io import wavfile
from scipy import signal
from arrangement.free_render import render
from arrangement.score_render import compile_score
rate,x=wavfile.read('song.wav',mmap=True)
assert not np.any(signal.resample_poly(x,1,2))
print(render([[.2, 2, 3, .5, .6]], len(x)/rate, 'draft.wav'))
open('mine.py','w').write('x=4')
""",
    )
    assert result.returncode == 0, result.stdout
    assert studio.read_bytes("draft.wav").startswith(b"RIFF")
    resumed = PythonStudio(studio.workspace, tmp_path / "audio.wav")
    result = run(resumed, "import mine; print(mine.x)")
    assert result.stdout == "4\n", result.stdout


def test_boundary(studio, tmp_path, monkeypatch):
    monkeypatch.setenv("RAGA_SECRET", "secret")
    (tmp_path / "private").write_text("private")
    result = run(
        studio,
        """
import os, socket, subprocess
assert "RAGA_SECRET" not in os.environ
for action in [
    lambda: open('../private').read(),
    lambda: open('../outside','w'),
    lambda: os.chmod('../private',0o700),
    lambda: open('song.wav','wb'),
    lambda: os.chmod('song.wav',0o700),
    lambda: os.rename('song.wav','copy.wav'),
    lambda: os.unlink('STUDIO.md'),
    lambda: open('arrangement/score_render.py','a'),
    lambda: open('examples/picked_guitar.py','w'),
    lambda: subprocess.run(['/usr/bin/true']),
    lambda: socket.socket().bind(('127.0.0.1',0)),
]:
    try:
        action()
    except OSError:
        continue
    raise AssertionError(action.__code__.co_firstlineno)
print('denied')
""",
    )
    assert result.returncode == 0, result.stdout
    assert result.stdout == "denied\n"
    assert not (tmp_path / "outside").exists()
    assert (tmp_path / "private").read_text() == "private"


def test_reads(studio, tmp_path):
    (studio.workspace / "link").symlink_to(tmp_path / "audio.wav")
    os.link(tmp_path / "audio.wav", studio.workspace / "hard")
    for path in ["../audio.wav", "/outside", "link", "hard"]:
        with pytest.raises(ValueError):
            studio.read_bytes(path)
    with pytest.raises(ValueError):
        studio.read_bytes("song.wav", max_bytes=100)


def test_limits(studio):
    result = run(studio, "print('x' * 1_000_000)")
    assert result.returncode == 0
    assert len(result.stdout) < 17000 and "truncated" in result.stdout
    result = run(studio, "while True: pass", timeout_seconds=0.4)
    assert result.returncode != 0
    assert "time limit exceeded" in result.stdout
    result = run(studio, "print(2)")
    assert result.stdout == "2\n"


def test_python_only_controls(studio, tmp_path):
    from arrangement.autonomous import act

    run(studio, 'print("ready")')
    trace: dict = {"turn": 0}
    dest = tmp_path / "result.wav"
    act(
        studio,
        tmp_path,
        trace,
        1,
        dest,
        "Intro\n```python\nlisten('song.wav',0,.5)\n```\nignore()",
        python_only=True,
    )
    assert trace["play"] == ["song.wav", 0, 0.5]
    error: dict = {"turn": 1}
    act(studio, tmp_path, error, 1, dest, "listen('../audio.wav')", python_only=True)
    assert "error" in error and "packet" not in error
    trace = {"turn": 2}
    doc = act(
        studio,
        tmp_path,
        trace,
        1,
        dest,
        """import json
path = "take.json"
with open(path,"w") as f:
    json.dump(dict(guide="Em",events=[[i/10,1,0,0.1,0.5] for i in range(10)]),f)
submit(path)
""",
        python_only=True,
    )
    assert doc and trace["submitted"] == "take.json"


def test_python_only_session(studio, tmp_path):
    from arrangement.autonomous import run_session

    run(studio, 'print("ready")')

    def request(prompt, packet, limit):
        assert 'submit("part.json")' in prompt and "tool header" not in prompt
        if packet is None:
            return 'listen("song.wav",0,1)'
        assert packet.startswith(b"RIFF")
        assert "Your files persist" in prompt
        return """import json
with open("part.json","w") as f:
    json.dump(dict(guide="Em",events=[[i/10,1,0,0.1,0.5] for i in range(10)]), f)
listen('song.wav',0,1)
submit('part.json')
"""

    doc = run_session(studio, tmp_path / "trace", request, python_only=True)
    assert len(doc["events"]) == 10


@pytest.fixture
def live(studio, tmp_path):
    with PythonStudio(
        tmp_path / "live", tmp_path / "audio.wav", persistent=True
    ) as session:
        yield session


def test_live_state(live, studio, tmp_path):
    first = """from scipy.io import wavfile
import numpy as np
sr,x=wavfile.read('song.wav')
def shape():return x.shape
open('saved','w').write('yes')
"""
    assert live.run(first).returncode == 0
    assert live.run("count=42;1/0").returncode == 1
    assert live.run("def x(").returncode == 1
    assert live.run("print(count,sr,shape(),np.max(x))").stdout == "42 8000 (8000,) 0\n"
    assert live.run("print('x'*1000000)").stdout.endswith("[output truncated]")
    assert live.run("print(count)").stdout == "42\n"
    assert live.run("#" + "x" * 100000 + "\nprint(5)").stdout == "5\n"
    with PythonStudio(
        tmp_path / "other", tmp_path / "audio.wav", persistent=True
    ) as other:
        assert other.run("print('count' in globals())").stdout == "False\n"
    assert studio.run(first).returncode == 0
    assert studio.run("print('x' in globals())").stdout == "False\n"
    proc = live._process
    live.close()
    assert proc.poll() is not None
    with pytest.raises(RuntimeError):
        live.run("print(1)")


def test_live_reset(live, monkeypatch):
    from arrangement import python_studio

    assert live.run("x=3;open('saved','w').write('yes')").returncode == 0
    result = live.run("while True: pass", timeout_seconds=0.3)
    assert (
        result.returncode
        and "time limit" in result.stdout
        and "state reset" in result.stdout
    )
    assert (
        live.run("print('x' in globals(),open('saved').read())").stdout == "False yes\n"
    )
    with monkeypatch.context() as patch:
        patch.setattr(python_studio, "_MAX_RSS", 40 * 1024**2)
        result = live.run("x=bytearray(60*1024**2);import time;time.sleep(.4)")
        assert result.returncode and "memory limit" in result.stdout
    assert live.run("import os;os._exit(0)").returncode
    assert live.run("print(123)").stdout == "123\n"
    assert live.resets == 3


def test_live_controls_and_boundary(live, tmp_path):
    from arrangement.autonomous import _with_controls

    assert live.run(_with_controls("x='C'; submit([[0,x]])", "action1")).returncode == 0
    assert live.run(_with_controls("print(x)", "action2")).stdout == "C\n"
    assert not (live.workspace / "action2").exists()
    assert live.run(_with_controls("listen('song.wav')", "action3")).returncode == 0
    assert b"listen" in live.read_bytes("action3")
    for code in [
        "open('../outside','w')",
        "open('song.wav','wb')",
        "import socket;socket.socket().bind(('127.0.0.1',0))",
    ]:
        assert live.run(code).returncode == 1
    assert not (tmp_path / "outside").exists()
    assert live.run("print(x)").stdout == "C\n"
