import fcntl
import platform
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from evals.baselines.enums import NOTE_KINDS, RILEY_KINDS, BaselineKind
from evals.baselines.parsers import parse_setup_manifest
from evals.baselines.planning import ASSETS, freeze_baselines, riley_diff
from evals.baselines.schemas import (
    BaselineConfig,
    BaselineSet,
    BasicPitchSettings,
    SetupReceipt,
    SetupSource,
)
from evals.experiment_plan import sha256
from evals.persistence import replace_private, save_bytes


def _verified(path: Path, expected: str) -> bytes:
    raw = path.read_bytes()
    if sha256(raw) != expected:
        raise ValueError(f"setup asset checksum mismatch: {path}")
    return raw


def _command(args: list[str], cwd: Path | None = None) -> None:
    subprocess.run(args, cwd=cwd, check=True, stdout=sys.stderr)


def _specialist(root: Path, source: SetupSource, python_version: str) -> BaselineConfig:
    patch = ASSETS / source.patch
    lock = ASSETS / source.requirements
    _verified(patch, source.patch_sha256)
    locked = _verified(lock, source.requirements_sha256)
    checkout = root / source.directory
    if not checkout.exists():
        _command(["git", "init", str(checkout)])
        _command(["git", "remote", "add", "origin", source.repository], checkout)
        _command(["git", "fetch", "--depth", "1", "origin", source.revision], checkout)
        _command(["git", "checkout", "--detach", source.revision], checkout)
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=checkout, text=True
    ).strip()
    remote = subprocess.check_output(
        ["git", "remote", "get-url", "origin"], cwd=checkout, text=True
    ).strip()
    if revision != source.revision or remote.removesuffix(".git") != source.repository:
        raise ValueError(
            "existing baseline checkout differs; choose a new setup directory"
        )
    diff = (
        riley_diff(checkout)
        if source.kind in RILEY_KINDS
        else subprocess.check_output(["git", "diff", "--binary"], cwd=checkout)
    )
    if not diff and patch.read_bytes():
        _command(["git", "apply", "--check", str(patch)], checkout)
        _command(["git", "apply", str(patch)], checkout)
    elif diff != patch.read_bytes():
        raise ValueError(
            "existing checkout has unexpected edits; choose a new setup directory"
        )
    for checkpoint in source.checkpoints:
        target = checkout / checkpoint.path
        if checkpoint.url and not target.exists():
            with urllib.request.urlopen(checkpoint.url, timeout=120) as response:
                data = response.read()
            if sha256(data) != checkpoint.sha256:
                raise ValueError(f"downloaded checkpoint checksum mismatch: {target}")
            save_bytes(target, data)
        _verified(target, checkpoint.sha256)
    exclude = checkout / ".git/info/exclude"
    existing = exclude.read_text()
    for pattern in ("/.venv/", "__pycache__/", "*.pyc"):
        if pattern not in existing.splitlines():
            existing += "\n" + pattern + "\n"
    exclude.write_text(existing)
    environment = checkout / ".venv"
    python = environment / "bin/python"
    if not environment.exists():
        _command(["uv", "venv", "--python", python_version, str(environment)])
        _command(["uv", "pip", "sync", "--python", str(python), str(lock)])
    version = subprocess.check_output(
        [str(python), "-c", "import platform; print(platform.python_version())"],
        text=True,
    ).strip()
    installed = subprocess.check_output(
        ["uv", "pip", "freeze", "--python", str(python)], text=True
    )
    if version != python_version or installed != locked.decode():
        raise ValueError(
            "existing baseline environment differs; choose a new setup directory"
        )
    _command(["uv", "pip", "check", "--python", str(python)])
    saved_lock = root / source.requirements
    if saved_lock.exists() and saved_lock.read_bytes() != locked:
        raise ValueError("existing dependency lock differs")
    saved_lock.write_bytes(locked)
    return BaselineConfig(
        name=source.kind.value,
        kind=source.kind,
        checkout=str(checkout),
        python=str(python),
        requirements=str(saved_lock),
        basic_pitch=BasicPitchSettings(
            checkpoint=str(checkout / source.checkpoints[0].path)
        )
        if source.kind == BaselineKind.BASIC_PITCH
        else None,
    )


def setup_baselines(
    root: Path,
    *,
    with_chordformer: bool = False,
    local_weights: Path | None = None,
    notes_only: bool = False,
    with_riley: bool = False,
) -> SetupReceipt:
    if with_riley and not notes_only:
        raise ValueError("--with-riley requires --notes-only")
    if notes_only and (with_chordformer or local_weights is not None):
        raise ValueError(
            "note-only setup cannot select chord baselines or local weights"
        )
    manifest = parse_setup_manifest((ASSETS / "manifest.json").read_bytes())
    if platform.system() != manifest.platform or platform.machine() != manifest.machine:
        raise ValueError("the pinned setup currently supports macOS arm64 only")
    if local_weights is not None:
        for item in manifest.local_weights:
            _verified(local_weights / item.path, item.sha256)
    root = root.absolute()
    receipt_path = root / "setup.json"
    if receipt_path.exists():
        try:
            previous = SetupReceipt.model_validate_json(receipt_path.read_bytes())
        except ValueError as exc:
            raise ValueError(
                "existing setup metadata is not managed by this command; choose a new directory"
            ) from exc
        if (
            previous.root != str(root)
            or previous.local_weights_available != (local_weights is not None)
            or previous.chordformer_diagnostic_only != with_chordformer
            or previous.notes_only != notes_only
            or any(s.kind in RILEY_KINDS for s in previous.baselines.systems)
            != with_riley
        ):
            raise ValueError("existing setup selection differs; choose a new directory")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (root / ".setup.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        systems = (
            []
            if notes_only
            else [BaselineConfig(name="signal", kind=BaselineKind.SIGNAL)]
        )
        for source in manifest.systems:
            if (source.kind in NOTE_KINDS) != notes_only:
                continue
            if source.kind in RILEY_KINDS and not with_riley:
                continue
            if source.kind == BaselineKind.CHORDFORMER and not with_chordformer:
                continue
            systems.append(_specialist(root, source, manifest.python))
        if local_weights is not None:
            destination = root / "weights"
            destination.mkdir(exist_ok=True)
            for item in manifest.local_weights:
                target = destination / item.path
                raw = _verified(local_weights / item.path, item.sha256)
                if target.exists() and target.read_bytes() != raw:
                    raise ValueError("existing local weight file differs")
                target.write_bytes(raw)
            fitted = destination / "logit-w0-r1.npy"
            if (
                fitted.exists()
                and fitted.read_bytes() != (destination / "fitted.npy").read_bytes()
            ):
                raise ValueError("existing Fitted weights differ")
            shutil.copyfile(destination / "fitted.npy", fitted)
            systems.extend(
                (
                    BaselineConfig(
                        name="fitted",
                        kind=BaselineKind.FITTED,
                        weights_dir=str(destination),
                    ),
                    BaselineConfig(
                        name="sparse",
                        kind=BaselineKind.SPARSE,
                        weights_dir=str(destination),
                    ),
                )
            )
        settings_path = root / "baselines.json"
        settings = BaselineSet(v=1, systems=tuple(systems))
        if (
            settings_path.exists()
            and settings_path.read_text() != settings.model_dump_json(indent=2)
        ):
            raise ValueError(
                "existing setup configuration differs; choose a new setup directory"
            )
        replace_private(settings_path, settings.model_dump_json(indent=2))
        pinned = freeze_baselines(settings_path)
        pinned_path = root / "baselines.pinned.json"
        if (
            pinned_path.exists()
            and BaselineSet.model_validate_json(pinned_path.read_bytes()) != pinned
        ):
            raise ValueError(
                "existing pinned baseline settings differ; choose a new directory"
            )
        replace_private(pinned_path, pinned.model_dump_json(indent=2))
        receipt = SetupReceipt(
            v=1,
            root=str(root),
            python=manifest.python,
            platform=platform.system(),
            machine=platform.machine(),
            baselines=pinned,
            local_weights_available=local_weights is not None,
            chordformer_diagnostic_only=with_chordformer,
            notes_only=notes_only,
        )
        replace_private(root / "setup.json", receipt.model_dump_json(indent=2))
        return receipt
