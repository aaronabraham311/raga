import ctypes
import hashlib
import json
import math
import os
import resource
import select
import shutil
import signal
import stat
import subprocess
import sys
import sysconfig
import tempfile
import time
import traceback
from pathlib import Path

_MAX_RSS = 1536 * 1024**2
_MAX_FILE = 320 * 1024**2
_MAX_WORKSPACE = 1024**3
_MAX_OUTPUT = 16384
_MODULES = (
    "examples/picked_guitar.py",
    "arrangement/score_render.py",
    "arrangement/free_render.py",
)
_GUIDE = """# Python studio

Each command starts a fresh interpreter. Files in the current directory persist.
The read-only recording is song.wav. Use relative paths and save your scripts.
NumPy, SciPy and the Python standard library are available. No network, shell,
subprocesses or audio devices. Write WAVs with scipy.io.wavfile.write and
request listening separately. Seconds are measured from recording start.

    from scipy.io import wavfile
    sr, samples = wavfile.read('song.wav', mmap=True)
    duration = len(samples) / sr
    from arrangement.free_render import render
    notes = [[1.0, 2, 3, 0.5, 0.6]]
    metrics = render(notes, duration, 'guitar.wav')

Each note is [seconds, string, absolute fret, length seconds, velocity].
Standard tuning, string 1 high E to 6 low E. Frets 0..24 include capo.
Length 0.005..30, velocity 0..1. The next attack ends the previous note
on that string. Up to 30000 notes. Guitar output is mono 22050 Hz.

    from arrangement.score_render import compile_score, render_score
    events, diagnostics = compile_score(score, duration)
    events, diagnostics = render_score(score, duration, 'draft.wav')

Example score fragment, illustrative only:
{"capo":0,"start":0,"bar_seconds":2,"grouping":[2,2,2,2],
 "guide":"Count in eighths","shapes":{"G":"320003","C":"x32010"},
 "patterns":{"p":"B . 3 2 D . 12 ."},"phrases":{"a":"G C G+C@5 -"},
 "sections":[["Section","p","a a"]]}

Use shape names and six low-to-high frets relative to capo (0..9, x muted).
Grouping sums to 3..12 equal slots per bar. Each pattern has one token
per slot. B bass, D U down/up, d u gentle, X chop, dot sustain, dash cut,
digits pluck particular strings together. Space-separated phrase bars may
change shape inside a bar at one-based slots. A dash means a rest bar.
Sections are [label, pattern name, space-separated phrase names].
Read arrangement/score_render.py, arrangement/free_render.py and
examples/picked_guitar.py for the exact implementations.
"""


def _profile(root, packages):
    def quoted(path):
        return json.dumps(str(path), ensure_ascii=False)

    libraries = [
        Path(sys.base_prefix).resolve(),
        packages / "numpy",
        packages / "scipy",
        Path("/usr/lib"),
        Path("/System/Library"),
    ]
    runtime = " ".join(f"(subpath {quoted(path)})" for path in libraries)
    protected = " ".join(
        f"(require-not (subpath {quoted(root / name)}))"
        for name in ("song.wav", "STUDIO.md", "examples", "arrangement")
    )
    return f"""
(version 1)
(deny default)
(allow file-read* file-map-executable {runtime})
(allow file-read* (subpath {quoted(root)}) (literal "/dev/urandom"))
(allow file-read* (literal {quoted(packages)}))
(allow file-write* (require-all (subpath {quoted(root)})
    (require-not (literal {quoted(root)})) {protected}))
(allow sysctl-read (sysctl-name-prefix "hw.") (sysctl-name "kern.hostname")
    (sysctl-name "kern.ostype") (sysctl-name "kern.osrelease")
    (sysctl-name "kern.version"))
"""


def _cells(status_fd):
    # This loop and its namespace are untrusted. The parent owns all limits.
    env = {"__name__": "__main__"}
    commands = sys.stdin.detach()
    sys.stdin = sys.__stdin__ = None
    for line in commands:
        status = b"0"
        try:
            exec(compile(json.loads(line), "<studio>", "exec"), env)
        except BaseException:
            traceback.print_exc()
            status = b"1"
        sys.stdout.flush()
        sys.stderr.flush()
        os.write(status_fd, status)


def _worker():
    root = Path.cwd()
    packages = Path(sys.argv[1])
    cpu = int(sys.argv[2])
    profile = _profile(root, packages)
    for limit, value in (
        (resource.RLIMIT_CPU, cpu),
        (resource.RLIMIT_FSIZE, _MAX_FILE),
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_NOFILE, 128),
    ):
        resource.setrlimit(limit, (value, value))
    os.umask(0o077)
    # Apply Seatbelt before reading the untrusted program or importing local
    # modules. The isolated interpreter was started without site or user paths.
    lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
    error = ctypes.c_char_p()
    if lib.sandbox_init(profile.encode(), 0, ctypes.byref(error)) != 0:
        print("macOS sandbox unavailable", error.value, file=sys.stderr)
        sys.exit(125)
    sys.path.extend([str(packages), str(root)])
    if len(sys.argv) == 4:
        return _cells(int(sys.argv[3]))
    code = sys.stdin.buffer.read()
    exec(compile(code, "<studio>", "exec"), {"__name__": "__main__"})


def _disk_limit_reached(root):
    total = 0
    count = 0
    directories = [root]
    while directories:
        with os.scandir(directories.pop()) as entries:
            for entry in entries:
                count += 1
                info = entry.stat(follow_symlinks=False)
                total += info.st_size
                if total > _MAX_WORKSPACE or count > 1024:
                    return True
                if stat.S_ISDIR(info.st_mode):
                    directories.append(entry.path)
    return False


def _collect(process, root, deadline):
    info = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    task = (ctypes.c_uint64 * 12)()
    output = bytearray()
    fd = process.stdout.fileno()
    os.set_blocking(fd, False)
    reason = ""
    check_at = 0
    while True:
        data = os.read(fd, 65536) if select.select([fd], [], [], 0.025)[0] else None
        if data:
            output.extend(data[: _MAX_OUTPUT + 1 - len(output)])
        if data == b"" and process.poll() is not None:
            break
        now = time.monotonic()
        if now >= deadline:
            reason = "time limit exceeded"
            break
        if now >= check_at:
            check_at = now + 0.05
            # PROC_PIDTASKINFO, second 64-bit field is resident bytes.
            size = info(process.pid, 4, 0, task, ctypes.sizeof(task))
            if size != ctypes.sizeof(task):
                # A worker can exit between the pipe read and proc_pidinfo.
                try:
                    process.wait(timeout=0.01)
                except subprocess.TimeoutExpired:
                    reason = "cannot monitor memory"
                    break
            elif task[1] > _MAX_RSS:
                reason = "memory limit exceeded"
                break
            try:
                if _disk_limit_reached(root):
                    reason = "workspace limit exceeded"
                    break
            except FileNotFoundError:
                pass  # Scratch file removed while scanning.
    if reason:
        process.kill()
    status = process.wait()
    text = output[:_MAX_OUTPUT].decode("utf-8", errors="replace")
    if len(output) > _MAX_OUTPUT:
        text += "\n[output truncated]"
    if reason:
        text += f"\n[{reason}]"
    return subprocess.CompletedProcess(
        ["python"], status, text.replace(str(root), ".").replace(str(Path.home()), "~")
    )


class PythonStudio:
    """One isolated local workspace per song and arranger. Calls must be serial."""

    def __init__(self, workspace: Path, audio: Path, *, persistent=False):
        if sys.platform != "darwin":
            raise RuntimeError("PythonStudio requires macOS Seatbelt")
        workspace = Path(workspace)
        if workspace.is_symlink():
            raise ValueError("workspace must be a private directory")
        workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.persistent = persistent
        self._process = None
        self._closed = False
        self.peak_bytes = 0
        self.resets = 0
        guide = _GUIDE
        if persistent:
            guide = guide.replace(
                "Each command starts a fresh interpreter.",
                "The Python interpreter persists between commands.",
            )
        self.workspace = root = workspace.resolve(strict=True)
        if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o022:
            raise ValueError("workspace must be a private directory")
        if not any(root.iterdir()):
            with (
                Path(audio).open("rb") as source,
                (root / "song.wav").open("xb") as out,
            ):
                shutil.copyfileobj(source, out)
            (root / "STUDIO.md").write_text(guide)
            for name in _MODULES:
                dest = root / name
                dest.parent.mkdir(exist_ok=True)
                shutil.copyfile(Path(__file__).parents[1] / name, dest)
        else:
            with Path(audio).open("rb") as source:
                digest = hashlib.file_digest(source, "sha256").digest()
            if hashlib.sha256(self.read_bytes("song.wav")).digest() != digest:
                raise ValueError("wrong recording for this workspace")
            if self.read_bytes("STUDIO.md") != guide.encode():
                raise ValueError("studio documentation mismatch")
            for name in _MODULES:
                if (
                    self.read_bytes(name)
                    != (Path(__file__).parents[1] / name).read_bytes()
                ):
                    raise ValueError("studio library mismatch")

    def read_bytes(self, path: str, *, max_bytes: int = _MAX_FILE) -> bytes:
        name = Path(path)
        if name.is_absolute() or ".." in name.parts or not name.parts:
            raise ValueError("use a relative workspace path")
        dest = self.workspace
        for part in name.parts:
            dest = dest / part
            if dest.is_symlink():
                raise ValueError("symlinks are prohibited")
        with os.fdopen(
            os.open(dest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("expected a regular file without links")
            if info.st_size > max_bytes:
                raise ValueError("file too large")
            return f.read(max_bytes + 1)

    def run(self, code: str, *, timeout_seconds: float = 30):
        if self._closed:
            raise RuntimeError("Studio closed")
        if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 120:
            raise ValueError("timeout must be in (0,120]")
        if len(code.encode()) > 256 * 1024:
            raise ValueError("program too large")
        if self.persistent:
            return self._run_cell(code, timeout_seconds)
        with tempfile.TemporaryFile() as stdin:
            stdin.write(code.encode())
            stdin.seek(0)
            with self._launch(stdin, math.ceil(timeout_seconds)) as process:
                try:
                    return _collect(
                        process, self.workspace, time.monotonic() + timeout_seconds
                    )
                finally:
                    if process.poll() is None:
                        process.kill()

    def _launch(self, stdin, cpu, status_fd=None):
        root = self.workspace
        return subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-S",
                "-u",
                str(Path(__file__).resolve()),
                str(Path(sysconfig.get_path("purelib")).resolve()),
                str(cpu),
                *([] if status_fd is None else [str(status_fd)]),
            ],
            cwd=root,
            env={
                "HOME": str(root),
                "TMPDIR": str(root),
                "OPENBLAS_NUM_THREADS": "1",
                "VECLIB_MAXIMUM_THREADS": "1",
                "OMP_NUM_THREADS": "1",
            },
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            pass_fds=() if status_fd is None else (status_fd,),
        )

    def _stop(self):
        if self._process is not None:
            with self._process as process:
                process.kill()
                process.wait()
            os.close(self._status)
            self._process = None

    def close(self):
        self._stop()
        self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _start(self):
        # PROC_PIDTASKINFO reports cumulative CPU time in mach ticks.
        self._info = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
        scale = (ctypes.c_uint32 * 2)()
        if ctypes.CDLL(None).mach_timebase_info(scale) or not scale[1]:
            raise RuntimeError("Cannot read CPU timebase")
        self._seconds = scale[0] / scale[1] / 1e9
        self._status, writer = os.pipe()
        try:
            self._process = self._launch(subprocess.PIPE, 3600, writer)
        except BaseException:
            os.close(self._status)
            raise
        finally:
            os.close(writer)
        for io in (
            self._process.stdin.fileno(),
            self._process.stdout.fileno(),
            self._status,
        ):
            os.set_blocking(io, False)

    def _sample(self):
        task = (ctypes.c_uint64 * 12)()
        if self._info(
            self._process.pid, 4, 0, task, ctypes.sizeof(task)
        ) != ctypes.sizeof(task):
            raise ChildProcessError("worker exited or unavailable")
        self.peak_bytes = max(self.peak_bytes, task[1])
        if task[1] > _MAX_RSS:
            raise MemoryError("memory limit exceeded")
        try:
            if _disk_limit_reached(self.workspace):
                raise OSError("workspace limit exceeded")
        except FileNotFoundError:
            pass
        return (task[2] + task[3]) * self._seconds

    def _run_cell(self, code, timeout):
        output = bytearray()
        try:
            fresh = self._process is None
            if fresh:
                self._start()
            process = self._process
            cpu = self._sample()
            if not fresh:
                process.send_signal(signal.SIGCONT)
            status = self._exchange(
                code, output, time.monotonic() + timeout, cpu + timeout
            )
        except (OSError, MemoryError) as exc:
            self._stop()
            self.resets += 1
            status = -9
            message = f"\n[{exc}. Python state reset. Files persist.]"
        else:
            message = ""
        text = output[:_MAX_OUTPUT].decode("utf-8", errors="replace")
        if len(output) > _MAX_OUTPUT:
            text += "\n[output truncated]"
        text = (
            (text + message)
            .replace(str(self.workspace), ".")
            .replace(str(Path.home()), "~")
        )
        return subprocess.CompletedProcess(["python"], status, text)

    def _exchange(self, code, output, deadline, cpu_deadline):
        process = self._process
        src = process.stdout.fileno()
        dest = process.stdin.fileno()
        pending = memoryview((json.dumps(code) + "\n").encode())
        check_at = 0

        def drain():
            data = os.read(src, 65536)
            if not data:
                raise ChildProcessError("worker exited")
            output.extend(data[: _MAX_OUTPUT + 1 - len(output)])

        while True:
            now = time.monotonic()
            if now >= deadline:
                raise TimeoutError("time limit exceeded")
            if now >= check_at:
                if self._sample() >= cpu_deadline:
                    raise TimeoutError("CPU time limit exceeded")
                check_at = now + 0.05
            readers, writers, _ = select.select(
                [src, self._status], [dest] if pending else [], [], 0.025
            )
            if writers:
                pending = pending[os.write(dest, pending[:4096]) :]
            if src in readers:
                drain()
            if self._status in readers:
                status = os.read(self._status, 2)
                if pending or status not in (b"0", b"1"):
                    raise ChildProcessError("worker stopped unexpectedly")
                # Freeze all threads between cells, including during host file reads.
                process.send_signal(signal.SIGSTOP)
                while True:
                    pid, state = os.waitpid(process.pid, os.WUNTRACED | os.WNOHANG)
                    if pid:
                        if not os.WIFSTOPPED(state):
                            process.returncode = os.waitstatus_to_exitcode(state)
                            raise ChildProcessError("worker exited")
                        break
                    if time.monotonic() >= deadline:
                        raise TimeoutError("time limit exceeded")
                    time.sleep(0.001)
                while select.select([src], [], [], 0)[0]:
                    drain()
                if self._sample() >= cpu_deadline or time.monotonic() >= deadline:
                    raise TimeoutError("time limit exceeded")
                return int(status)


if __name__ == "__main__":
    _worker()
