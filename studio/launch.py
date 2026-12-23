from pathlib import Path

from .database import data_directory

DEMO_MARKER = ".raga-studio-demo"


def client_directory() -> Path:
    directory = Path(__file__).resolve().parents[1] / "client/out"
    if not directory.is_dir():
        raise ValueError("Build Studio first: npm --prefix client run build")
    return directory


def personal_directory(value: Path | None) -> Path:
    directory = data_directory(value)
    if any(
        (parent / DEMO_MARKER).exists() for parent in (directory, *directory.parents)
    ):
        raise ValueError("This is a demo library. Choose a personal data directory.")
    return directory


def demo_directory(value: Path) -> Path:
    directory = data_directory(value)
    personal = data_directory()
    if (
        directory == personal
        or directory.is_relative_to(personal)
        or personal.is_relative_to(directory)
    ):
        raise ValueError("Demo data must be separate from the personal library.")
    marker = directory / DEMO_MARKER
    if directory.exists() and any(directory.iterdir()):
        if marker.is_symlink() or not marker.is_file() or marker.read_text() != "1\n":
            raise ValueError("Use a new empty directory or an existing Studio demo.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not marker.exists():
        with marker.open("x") as stream:
            stream.write("1\n")
    return directory
