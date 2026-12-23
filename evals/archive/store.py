import hashlib
import stat
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from evals.archive.enums import EvidenceKind
from evals.archive.parsers import parse_checksums, parse_evidence_manifest
from evals.archive.schemas import (
    ArchivedExperiment,
    ArchiveImport,
    EvidenceFile,
    EvidenceManifest,
)
from evals.parsers import parse_experiment_plan
from evals.persistence import save_bytes, save_private
from evals.schemas import ExperimentPlan, QueueSnapshot


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def snapshot_id(manifest: EvidenceManifest) -> str:
    return digest(manifest.model_dump_json().encode())


def _directory(path: Path) -> None:
    if path.is_symlink():
        raise ValueError("archive directories cannot be symlinks")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)


def _object_path(root: Path, sha256: str) -> Path:
    return root / "objects" / sha256[:2] / sha256


def put_file(root: Path, path: str, raw: bytes) -> EvidenceFile:
    if root.is_symlink() or (root / "objects").is_symlink():
        raise ValueError("archive object directories cannot be symlinks")
    sha256 = digest(raw)
    target = _object_path(root, sha256)
    _directory(target.parent)
    try:
        save_bytes(target, raw)
    except FileExistsError:
        if target.is_symlink() or target.read_bytes() != raw:
            raise ValueError("content-addressed evidence was changed") from None
    return EvidenceFile(path=path, sha256=sha256, size=len(raw))


def read_file(root: Path, item: EvidenceFile) -> bytes:
    target = _object_path(root, item.sha256)
    if (
        root.is_symlink()
        or (root / "objects").is_symlink()
        or target.is_symlink()
        or target.parent.is_symlink()
    ):
        raise ValueError("evidence object cannot be a symlink")
    raw = target.read_bytes()
    if len(raw) != item.size or digest(raw) != item.sha256:
        raise ValueError(f"evidence checksum mismatch: {item.path}")
    return raw


def finish_snapshot(
    root: Path,
    files: tuple[EvidenceFile, ...],
    experiments: tuple[ArchivedExperiment, ...],
) -> ArchiveImport:
    manifest = EvidenceManifest(
        v=1,
        captured_at=datetime.now(UTC),
        experiments=tuple(sorted(experiments, key=lambda item: item.prefix)),
        files=tuple(sorted(files, key=lambda item: item.path)),
    )
    parse_evidence_manifest(manifest.model_dump_json().encode())
    identity = snapshot_id(manifest)
    directory = root / "snapshots"
    _directory(directory)
    for saved_path in directory.glob("*.json"):
        if saved_path.is_symlink():
            raise ValueError("snapshot cannot be a symlink")
        saved = parse_evidence_manifest(saved_path.read_bytes())
        if snapshot_id(saved) != saved_path.stem:
            raise ValueError("saved snapshot manifest checksum mismatch")
        if saved.model_dump(exclude={"captured_at"}) == manifest.model_dump(
            exclude={"captured_at"}
        ):
            return ArchiveImport(
                snapshot_id=saved_path.stem,
                files=len(saved.files),
                experiments=len(saved.experiments),
            )
    target = directory / f"{identity}.json"
    try:
        save_private(target, manifest.model_dump_json(indent=2))
    except FileExistsError:
        saved = parse_evidence_manifest(target.read_bytes())
        if snapshot_id(saved) != identity:
            raise ValueError("saved snapshot differs from evidence identity") from None
    return ArchiveImport(
        snapshot_id=identity, files=len(files), experiments=len(experiments)
    )


def load_snapshots(root: Path) -> tuple[tuple[str, EvidenceManifest], ...]:
    manifests = []
    directory = root / "snapshots"
    if root.is_symlink() or directory.is_symlink():
        raise ValueError("snapshot directory cannot be a symlink")
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink():
            raise ValueError("snapshot cannot be a symlink")
        manifest = parse_evidence_manifest(path.read_bytes())
        identity = snapshot_id(manifest)
        if path.stem != identity:
            raise ValueError("snapshot manifest checksum mismatch")
        for item in manifest.files:
            read_file(root, item)
        manifests.append((identity, manifest))
    if not manifests:
        raise ValueError("archive contains no snapshots")
    return tuple(sorted(manifests, key=lambda item: (item[1].captured_at, item[0])))


def import_legacy_snapshot(source: Path, root: Path) -> ArchiveImport:
    _directory(root)
    with zipfile.ZipFile(source) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names):
            raise ValueError("snapshot ZIP contains duplicate members")
        checksums = parse_checksums(archive.read("checksums.json"))
        if set(names) != set(checksums) | {"checksums.json"}:
            raise ValueError("snapshot ZIP inventory differs from its checksums")
        files = []
        for name in sorted(names):
            info = archive.getinfo(name)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("snapshot ZIP cannot contain symlinks")
            raw = archive.read(name)
            if name != "checksums.json" and digest(raw) != checksums[name]:
                raise ValueError(f"snapshot ZIP checksum mismatch: {name}")
            files.append(put_file(root, name, raw))
    return finish_snapshot(
        root,
        tuple(files),
        (
            ArchivedExperiment(prefix="baselines", kind=EvidenceKind.FRESH),
            ArchivedExperiment(prefix="replay", kind=EvidenceKind.HISTORICAL_REPLAY),
            ArchivedExperiment(prefix="mock", kind=EvidenceKind.MOCK),
        ),
    )


def _capture_files(
    source: Path, root: Path, prefix: str, plans: tuple[ExperimentPlan, ...]
) -> tuple[EvidenceFile, ...]:
    files = []
    _directory(root)
    paths = tuple(sorted(source.rglob("*")))
    for path in paths:
        if path.is_symlink():
            raise ValueError("experiment evidence cannot contain symlinks")
        if path.is_file():
            before = path.stat()
            raw = path.read_bytes()
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (
                after.st_size,
                after.st_mtime_ns,
            ):
                raise ValueError("experiment changed while capturing evidence")
            files.append(put_file(root, f"{prefix}/{path.relative_to(source)}", raw))
    references = {}
    manifests = {}
    for plan in plans:
        for clip in plan.clips:
            dataset = Path(clip.root)
            raw_manifest = (dataset / "manifest.json").read_bytes()
            if digest(raw_manifest) != clip.manifest_sha256:
                raise ValueError("dataset manifest changed before archival")
            manifests[f"manifests/{clip.manifest_sha256}.json"] = raw_manifest
            for ref in clip.case.references:
                path = (dataset / ref.path).resolve(strict=True)
                if not path.is_relative_to(dataset.resolve()):
                    raise ValueError("reference path escapes dataset")
                raw = path.read_bytes()
                if digest(raw) != ref.sha256:
                    raise ValueError("reference changed before archival")
                references[f"labels/{ref.sha256}.json"] = raw
    for name, raw in sorted((manifests | references).items()):
        files.append(put_file(root, name, raw))
    return tuple(files)


def _capture_paths(source: Path, root: Path) -> tuple[Path, Path]:
    source, root = source.resolve(strict=True), root.resolve()
    if root.is_relative_to(source) or source.is_relative_to(root):
        raise ValueError("source and evidence archive must be separate directories")
    return source, root


def capture_experiment(source: Path, root: Path, kind: EvidenceKind) -> ArchiveImport:
    source, root = _capture_paths(source, root)
    plan = parse_experiment_plan((source / "plan.json").read_bytes())
    prefix = f"experiments/{plan.experiment_id}"
    return finish_snapshot(
        root,
        _capture_files(source, root, prefix, (plan,)),
        (ArchivedExperiment(prefix=prefix, kind=kind),),
    )


def capture_queue(source: Path, root: Path, kind: EvidenceKind) -> ArchiveImport:
    source, root = _capture_paths(source, root)
    raw = (source / "queue.json").read_bytes()
    snapshot = QueueSnapshot.model_validate_json(raw)
    if len({plan.experiment_id for plan in snapshot.plans}) != len(snapshot.plans):
        raise ValueError("queue has duplicate experiment identities")
    for plan in snapshot.plans:
        saved = source / "experiments" / plan.experiment_id / "plan.json"
        if parse_experiment_plan(saved.read_bytes()) != plan:
            raise ValueError("experiment plan differs from frozen queue")
    prefix = f"queues/{digest(raw)}"
    return finish_snapshot(
        root,
        _capture_files(source, root, prefix, snapshot.plans),
        tuple(
            ArchivedExperiment(
                prefix=f"{prefix}/experiments/{plan.experiment_id}", kind=kind
            )
            for plan in snapshot.plans
        ),
    )


def restore_archive(source: Path, target: Path) -> tuple[str, ...]:
    if target.resolve().is_relative_to(
        source.resolve()
    ) or source.resolve().is_relative_to(target.resolve()):
        raise ValueError("restore destination must be separate from the source archive")
    snapshots = load_snapshots(source)
    if target.exists():
        raise FileExistsError("restore destination must not exist")
    _directory(target)
    for identity, manifest in snapshots:
        for item in manifest.files:
            put_file(target, item.path, read_file(source, item))
        directory = target / "snapshots"
        _directory(directory)
        save_private(directory / f"{identity}.json", manifest.model_dump_json(indent=2))
    restored = load_snapshots(target)
    if [item[0] for item in restored] != [item[0] for item in snapshots]:
        raise ValueError("restored snapshot identities differ")
    return tuple(item[0] for item in restored)
