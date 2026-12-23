import json
import platform
import subprocess
from pathlib import Path

from evals.baselines.enums import NOTE_KINDS, RILEY_KINDS, BaselineKind
from evals.baselines.parsers import parse_baselines, parse_setup_manifest
from evals.baselines.schemas import BaselineConfig, BaselineSet
from evals.experiment_plan import frozen_file, sha256

ASSETS = Path(__file__).with_name("setup")
NOTE_WORKER = Path(__file__).with_name("basic_pitch_worker.py")


def riley_diff(checkout: Path) -> bytes:
    return subprocess.check_output(
        ["git", "-c", "diff.suppressBlankEmpty=true", "diff", "HEAD", "--binary"],
        cwd=checkout,
    )


def riley_checkpoint(config: BaselineConfig) -> Path:
    if not config.checkout or not config.requirements or config.basic_pitch is not None:
        raise ValueError("Riley requires a dedicated checkout and dependency lock")
    checkout = Path(config.checkout)
    manifest = parse_setup_manifest((ASSETS / "manifest.json").read_bytes())
    source = next(s for s in manifest.systems if s.kind == config.kind)
    (checkpoint,) = source.checkpoints
    path = checkout / checkpoint.path
    if sha256(path.read_bytes()) != checkpoint.sha256:
        raise ValueError(f"wrong checkpoint for {config.kind}")
    if sha256(Path(config.requirements).read_bytes()) != source.requirements_sha256:
        raise ValueError("unexpected Riley dependency lock")
    diff = riley_diff(checkout)
    if config.revision != source.revision or sha256(diff) != source.patch_sha256:
        raise ValueError("unexpected Riley inference source")
    return path


def _absolute(value: str | None, base: Path) -> str | None:
    if value is None:
        return None
    path = (base / value).absolute()
    if not path.exists():
        raise FileNotFoundError(path)
    return str(path)


def freeze_baselines(config_path: Path) -> BaselineSet:
    settings = parse_baselines(config_path.read_bytes())
    systems = []
    for system in settings.systems:
        config = system.model_copy(
            update={
                name: _absolute(getattr(system, name), config_path.resolve().parent)
                for name in (
                    "weights_dir",
                    "checkout",
                    "python",
                    "requirements",
                    "archive",
                )
            }
        )
        if config.kind == BaselineKind.BASIC_PITCH:
            if system.basic_pitch is None:
                raise ValueError(
                    "Basic Pitch requires a checkpoint and decoder settings"
                )
            config = config.model_copy(
                update={
                    "basic_pitch": system.basic_pitch.model_copy(
                        update={
                            "checkpoint": _absolute(
                                system.basic_pitch.checkpoint,
                                config_path.resolve().parent,
                            )
                        }
                    )
                }
            )
        files: set[Path] = set()
        revision = None
        environment = platform.platform()
        if config.kind == BaselineKind.ARCHIVE:
            if config.archive is None:
                raise ValueError("archived baseline requires predictions")
            files.add(Path(config.archive))
        elif config.kind in (BaselineKind.FITTED, BaselineKind.SPARSE):
            if config.weights_dir is None:
                raise ValueError("local classifier requires a weights directory")
            names = (
                ("logit-w0-r1.npy",)
                if config.kind == BaselineKind.FITTED
                else ("sparse.npz", "transition.npy", "fitted.npy")
            )
            files.update(Path(config.weights_dir) / name for name in names)
        elif config.kind in (
            BaselineKind.BTC,
            BaselineKind.CHORDFORMER,
            *NOTE_KINDS,
        ):
            if not config.checkout or not config.python or not config.requirements:
                raise ValueError(
                    "specialist requires checkout, Python and dependency lock"
                )
            checkout = Path(config.checkout)
            revision = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=checkout, text=True
            ).strip()
            names = (
                subprocess.check_output(["git", "ls-files", "-z"], cwd=checkout)
                .decode()
                .split("\0")
            )
            files.update(
                checkout / name
                for name in names
                if name
                and (
                    name.endswith((".py", ".yaml", ".pt", ".sdict", ".onnx"))
                    or name in ("LICENSE", "NOTICE", "pyproject.toml")
                    or name.startswith("data/")
                    and name.endswith(".txt")
                )
            )
            lock = Path(config.requirements)
            installed = subprocess.check_output(
                ["uv", "pip", "freeze", "--python", config.python], text=True
            )
            if installed != lock.read_text():
                raise ValueError("specialist dependencies differ from the saved lock")
            files.add(lock)
            if config.kind in RILEY_KINDS:
                files.add(
                    riley_checkpoint(config.model_copy(update={"revision": revision}))
                )
                files.add(NOTE_WORKER)
            if config.kind == BaselineKind.BASIC_PITCH:
                assert config.basic_pitch is not None
                checkpoint = Path(config.basic_pitch.checkpoint)
                if checkpoint.suffix != ".onnx":
                    raise ValueError("Basic Pitch requires an ONNX checkpoint")
                files.add(checkpoint)
            environment = subprocess.check_output(
                [
                    config.python,
                    "-c",
                    "import platform, sys; print(sys.version); print(platform.platform())",
                ],
                text=True,
            ).strip()
        elif config.kind != BaselineKind.SIGNAL:
            raise ValueError("unsupported baseline")
        systems.append(
            BaselineConfig.model_validate_json(
                json.dumps(
                    {
                        **config.model_dump(mode="json"),
                        "revision": revision,
                        "environment": environment,
                        "assets": [
                            frozen_file(path).model_dump(mode="json")
                            for path in sorted(files)
                        ],
                    }
                )
            )
        )
    return BaselineSet(v=1, systems=tuple(systems))
