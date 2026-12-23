import hashlib
import os
import stat
from pathlib import Path


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_regular(path: Path, limit: int) -> bytes:
    # No devices, FIFOs or leaf symlinks, including files supplied to the CLI.
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= limit:
            raise ValueError("Expected a nonempty bounded regular file")
        data = stream.read(limit + 1)
        if len(data) > limit or len(data) != metadata.st_size:
            raise ValueError("File changed or exceeds size limit")
        return data


def confined_file(root: Path, relative: str, limit: int) -> Path:
    path = root / relative
    if not path.is_relative_to(root) or ".." in path.parts:
        raise ValueError("Artifact outside library")
    ancestor = root
    for component in path.relative_to(root).parts:
        ancestor /= component
        if ancestor.is_symlink():
            raise ValueError("Symlink in library artifact")
    metadata = path.stat()
    if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= limit:
        raise ValueError("Invalid library artifact")
    return path
