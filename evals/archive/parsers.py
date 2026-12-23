from pathlib import PurePosixPath

from pydantic import TypeAdapter

from evals.archive.schemas import EvidenceManifest
from evals.schemas import SHA256


def validate_evidence_path(path: str) -> str:
    candidate = PurePosixPath(path)
    if (
        candidate.is_absolute()
        or not path
        or "\\" in path
        or ":" in path
        or any(part in ("", ".", "..") for part in path.split("/"))
    ):
        raise ValueError("evidence path must be a normalized relative path")
    return path


def parse_evidence_manifest(raw: bytes) -> EvidenceManifest:
    manifest = EvidenceManifest.model_validate_json(raw)
    paths = [validate_evidence_path(item.path) for item in manifest.files]
    prefixes = [validate_evidence_path(item.prefix) for item in manifest.experiments]
    if not paths or not prefixes:
        raise ValueError("archive must contain files and experiments")
    if len(set(paths)) != len(paths) or len(set(prefixes)) != len(prefixes):
        raise ValueError("duplicate evidence path or experiment prefix")
    for prefix in prefixes:
        if f"{prefix}/plan.json" not in paths:
            raise ValueError("archived experiment is missing its plan")
    return manifest


def parse_checksums(raw: bytes) -> dict[str, str]:
    values = TypeAdapter(dict[str, SHA256]).validate_json(raw)
    for path in values:
        validate_evidence_path(path)
    return values
