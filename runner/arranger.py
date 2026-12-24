import hashlib
import io
import json
import secrets
import shutil
import time
import zipfile
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from runner.arrangement.audio import prepared_metadata
from runner.arrangement.errors import IncompleteModelResponse
from runner.arrangement.parsers import python_program
from runner.arrangement.performance import publish_result
from runner.arrangement.prompts import clean, prompt
from runner.arrangement.schemas import (
    ActionObservation,
    ActionPlayback,
    ArrangementConfig,
    ArrangementStep,
)
from runner.arrangement.studio_tools import (
    MAX_SCORE_BYTES,
    _with_controls,
)
from runner.enums import ArrangementStage
from runner.modal_sandbox import ModalSandbox
from runner.sandbox import MAX_READ_BYTES, open_clip
from runner.tracing import redact

WORKSPACE = "/tmp/raga"
OUTPUT = WORKSPACE + "/cell-output.txt"
MODULES = (
    "free_render.py",
    "studio_tools.py",
    "picked_guitar.py",
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def audio_duration(audio):
    return prepared_metadata(audio).duration_seconds


def studio_archive():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in MODULES:
            source = Path(__file__).with_name("arrangement") / name
            archive.writestr("arrangement/" + name, source.read_bytes())
        archive.writestr("arrangement/__init__.py", "")
    return output.getvalue()


class ModalStudio:
    def __init__(self, sandbox):
        self.sandbox = sandbox

    def prepare(self):
        self.sandbox.upload(WORKSPACE + "/studio.zip", studio_archive())
        code = (
            "from pathlib import Path; import zipfile,os; "
            f"os.chdir({WORKSPACE!r}); "
            "zipfile.ZipFile('studio.zip').extractall('.'); "
            "Path('clip.wav').rename('song.wav'); "
            "Path('song.wav').chmod(0o444)"
        )
        if self.sandbox.run("python", "-c", code):
            raise RuntimeError("Could not stage the studio")
        guide = (
            "Persistent Python studio. Imports, variables, arrays and files persist. "
            "Read-only song.wav is the complete recording. NumPy, SciPy and the "
            "standard library are installed. No network, shell or subprocesses. "
            "Use relative workspace paths. The optional instrument API is in "
            "arrangement/free_render.py. "
            "Write arbitrary WAVs and request listen(path,start,duration)."
        )
        self.sandbox.upload(WORKSPACE + "/STUDIO.md", guide.encode())

    def execute(self, code):
        control = ".action-" + secrets.token_hex(16) + ".json"
        status = self.sandbox.run_cell(_with_controls(code, control), OUTPUT, 16385)
        output = self.sandbox.read(OUTPUT, max_bytes=16385)
        text = output[:16384].decode(errors="replace")
        if len(output) > 16384:
            text += "\n[output truncated]"
        if status:
            return status, text, None
        try:
            raw = self.sandbox.read(WORKSPACE + "/" + control, max_bytes=4096)
        except OSError:
            return status, text, None
        request = json.loads(raw)
        if not isinstance(request, dict) or set(request) not in (
            {"listen"},
            {"submit"},
        ):
            raise ValueError("Use listen or submit once at the end of a program")
        return status, text, request

    def artifact(self, path, *, playback=None):
        # Run the same confined regular-file reader as the local experiment.
        # Export in bounded chunks so the existing runner read limit stays intact.
        token = "/tmp/raga-export-" + secrets.token_hex(16)
        limit = MAX_SCORE_BYTES if playback is None else 1102544
        program = f"""
import json, hashlib, os
from pathlib import Path
os.chdir({WORKSPACE!r})
from arrangement.studio_tools import _workspace_file, listen
if {playback is not None!r}:
    data = listen(Path('.'), {path!r}, *{playback!r})
else:
    with _workspace_file(Path('.'), {path!r}, {limit}) as stream:
        data = stream.read({limit + 1})
if len(data) > {limit}:
    raise ValueError('Export exceeds limit')
chunks = [data[i:i+{MAX_READ_BYTES}] for i in range(0,len(data),{MAX_READ_BYTES})]
for i, chunk in enumerate(chunks):
    Path({token!r} + '-' + str(i)).write_bytes(chunk)
Path({token!r} + '.json').write_text(json.dumps(dict(size=len(data), chunks=len(chunks), sha256=hashlib.sha256(data).hexdigest())))
"""
        if self.sandbox.run("python", "-c", program):
            raise ValueError(
                "Cannot read artifact; use a regular relative workspace file and a valid interval"
            )
        meta = json.loads(self.sandbox.read(token + ".json", max_bytes=1024))
        if (
            type(meta.get("size")) is not int
            or not 0 < meta["size"] <= limit
            or type(meta.get("chunks")) is not int
            or meta["chunks"] != (meta["size"] + MAX_READ_BYTES - 1) // MAX_READ_BYTES
        ):
            raise ValueError("Invalid export size")
        data = b"".join(
            self.sandbox.read(token + "-" + str(i), max_bytes=MAX_READ_BYTES)
            for i in range(meta["chunks"])
        )
        if len(data) != meta["size"] or digest(data) != meta["sha256"]:
            raise ValueError("Artifact changed during retrieval")
        if playback is not None:
            # Decode independently on the host; never trust remote format claims.
            duration = audio_duration(data)
            if duration > 25.001:
                raise ValueError("Playback exceeds 25 seconds")
        return data


def _check_cancelled(cancelled):
    if cancelled is not None and cancelled():
        raise KeyboardInterrupt


def _report(
    progress: Callable[[ArrangementStep], None] | None,
    stage: ArrangementStage,
    turn: int | None = None,
    clip: bytes | None = None,
) -> None:
    if progress is not None:
        progress(
            ArrangementStep(
                stage=stage,
                turn=turn,
                clip_seconds=audio_duration(clip) if clip else None,
            )
        )


def run_arrangement(
    audio,
    model,
    folder,
    request,
    *,
    config: ArrangementConfig | None = None,
    create_sandbox=None,
    resume_from=None,
    cancelled=None,
    progress: Callable[[ArrangementStep], None] | None = None,
    observe: Callable[[ActionObservation], None] | None = None,
):
    config = config or ArrangementConfig()
    _check_cancelled(cancelled)
    metadata = prepared_metadata(audio)
    if not any(memoryview(audio)[44:]):
        raise ValueError("Recording is silent")
    duration = metadata.duration_seconds
    recording_format = (
        f"{metadata.channels} channels {metadata.sample_rate} Hz PCM16, "
        f"{metadata.frame_count} frames"
    )
    folder = Path(folder)
    if folder.exists():
        raise ValueError(
            "Use a fresh attempt directory; completed attempts are never overwritten"
        )
    folder.mkdir(parents=True, mode=0o700)
    history = []
    if resume_from is not None:
        previous = Path(resume_from)
        previous_metadata = json.loads((previous / "session.json").read_text())
        if (
            previous_metadata["model"] != model
            or previous_metadata["source_sha256"] != metadata.sha256
        ):
            raise ValueError("Recovery model or recording mismatch")
        history = json.loads((previous / "history.json").read_text())
        if any(row.get("interrupted") for row in history):
            raise ValueError("Cannot replay an interrupted cell; start a fresh attempt")
        if (
            (previous / "result").is_dir()
            or len(history) >= config.max_actions
            or any(row.get("submitted") for row in history)
        ):
            raise ValueError("Cannot recover a closed session")
        for row in history:
            if "packet" in row:
                source = previous / f"{row['turn']}.wav"
                if digest(source.read_bytes()) != row["packet"]:
                    raise ValueError("Recovery playback changed")
                shutil.copyfile(source, folder / source.name)
    started = time.monotonic()
    status = {
        "model": model,
        "source_sha256": metadata.sha256,
        "audio_metadata": asdict(metadata),
        "duration": duration,
        "config": config.model_dump(),
        "sandbox_cleanup_confirmed": None,
    }
    save(folder / "session.json", {**status, "status": "started"})
    save(folder / "history.json", history)
    factory = create_sandbox or (
        lambda: ModalSandbox.create(
            persistent_python=True,
            command_timeout_seconds=config.command_timeout_seconds,
            memory_limit_mib=config.memory_limit_mib,
            single_threaded=config.single_threaded,
            lifetime_seconds=config.lifetime_seconds,
            cpu_limit=config.cpu_limit,
        )
    )
    lifecycle = []

    def on_created(sandbox):
        status.update(sandbox=sandbox.sandbox_id, image=sandbox.image_revision)
        lifecycle.append({"kind": "sandbox_created", **status})
        save(folder / "lifecycle.json", lifecycle)

    def on_terminated(confirmed):
        status["sandbox_cleanup_confirmed"] = confirmed
        lifecycle.append({"kind": "sandbox_terminated", "confirmed": confirmed})

    _report(progress, ArrangementStage.PREPARING)
    try:
        with open_clip(
            factory, audio, on_created=on_created, on_terminated=on_terminated
        ) as sandbox:
            _check_cancelled(cancelled)
            studio = ModalStudio(sandbox)
            studio.prepare()
            if resume_from is not None:
                for row in history:
                    if not row.get("code", "").strip():
                        continue
                    code_status, output, _ = studio.execute(row["code"])
                    feedback = clean(output)
                    if code_status != row.get("exit", 0) or feedback != row["output"]:
                        raise RuntimeError(
                            f"Recovery output differs at action {row['turn']}; no model calls dispatched"
                        )
                status["recovered_actions"] = len(history)
                save(
                    folder / "recovery.json",
                    dict(
                        source=str(Path(resume_from).resolve()),
                        actions=len(history),
                        outputs_match=True,
                    ),
                )
            for turn in range(len(history), config.max_actions):
                _check_cancelled(cancelled)
                instructions, packet = prompt(
                    duration,
                    history,
                    folder,
                    recording_format=recording_format,
                    config=config,
                )
                _report(
                    progress,
                    ArrangementStage.LISTENING
                    if packet
                    else ArrangementStage.ARRANGING,
                    turn + 1,
                    packet,
                )
                incomplete = None
                try:
                    raw, receipt = request(
                        instructions, packet, config.max_output_tokens
                    )
                except IncompleteModelResponse as exc:
                    incomplete = exc
                    raw, receipt = "", exc.receipt_id
                _check_cancelled(cancelled)
                code = python_program(raw)
                record = dict(
                    turn=turn,
                    action="run_python",
                    note=code.split("\n")[0][:140],
                    code=code,
                    receipt=receipt,
                    output="",
                )
                accepted = None
                try:
                    if incomplete is not None:
                        record["response_incomplete"] = True
                        raise incomplete
                    if not code.strip():
                        raise ValueError(
                            "Empty response. Return one complete Python block"
                        )
                    _report(progress, ArrangementStage.EXECUTING, turn + 1)
                    exit_code, output, control = studio.execute(code)
                    record.update(exit=exit_code, output=clean(output))
                    if exit_code:
                        record["error"] = (
                            "Python error. Existing variables remain available; correct the program"
                        )
                    elif control and "listen" in control:
                        query = control["listen"]
                        if not isinstance(query, list) or len(query) != 3:
                            raise ValueError("Use listen(path,start,duration)")
                        path, start, length = query
                        if type(length) not in (float, int):
                            raise ValueError("Playback duration must be numeric")
                        length = min(length, 25)
                        _report(progress, ArrangementStage.EXTRACTING, turn + 1)
                        playback = studio.artifact(path, playback=[start, length])
                        (folder / f"{turn}.wav").write_bytes(playback)
                        record.update(
                            packet=digest(playback), play=[path, start, length]
                        )
                    elif control and "submit" in control:
                        _check_cancelled(cancelled)
                        _report(progress, ArrangementStage.RENDERING, turn + 1)
                        submitted = studio.artifact(control["submit"])
                        accepted = publish_result(
                            submitted, duration, folder / "result"
                        )
                        record["submitted"] = control["submit"]
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    IndexError,
                    OSError,
                    RecursionError,
                    OverflowError,
                ) as exc:
                    record["error"] = redact(str(exc))[:700]
                except BaseException as exc:
                    record.update(
                        interrupted=True,
                        error="Cancelled by user"
                        if isinstance(exc, KeyboardInterrupt)
                        else redact(str(exc))[:700],
                    )
                    raise
                finally:
                    history.append(record)
                    save(folder / "history.json", history)
                    if observe is not None and not record.get("interrupted"):
                        play = record.get("play")
                        observe(
                            ActionObservation(
                                turn=turn + 1,
                                code=code,
                                output=str(record.get("output", "")),
                                error=str(record.get("error", "")),
                                playback=ActionPlayback(
                                    source_recording=play[0] == "song.wav",
                                    start_seconds=float(play[1]),
                                    duration_seconds=float(play[2]),
                                )
                                if isinstance(play, list) and len(play) == 3
                                else None,
                                submitted=bool(record.get("submitted")),
                            )
                        )
                if accepted is not None:
                    _report(progress, ArrangementStage.SAVING)
                    status.update(status="complete", result_dir="result")
                    break
            else:
                raise RuntimeError("Action limit reached without a valid arrangement")
    except KeyboardInterrupt:
        status.update(status="cancelled", error="Cancelled by user")
        lifecycle.append({"kind": "attempt_cancelled", "error": status["error"]})
        raise
    except BaseException as exc:
        status.update(status="failed", error=redact(str(exc)))
        lifecycle.append({"kind": "attempt_failed", "error": status["error"]})
        raise
    finally:
        # A successfully published result remains usable even if bookkeeping
        # or sandbox termination fails. Do not overwrite or regenerate it.
        if (folder / "result").is_dir():
            status["result_dir"] = "result"
        status.update(actions=len(history), elapsed_seconds=time.monotonic() - started)
        save(folder / "session.json", status)
        save(folder / "lifecycle.json", lifecycle)
    return status
