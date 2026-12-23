import json
import os
import subprocess
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

EVALUATION_TESTS = {
    "test_aam.py",
    "test_aam_full.py",
    "test_batch.py",
    "test_chord_scoring.py",
    "test_experiment.py",
    "test_guitarset.py",
    "test_manifest.py",
    "test_melody_scoring.py",
    "test_transcription.py",
    "test_vocadito.py",
}
STUDIO_TESTS = {"test_database.py", "test_studio.py"}
SHARED_INPUTS = (
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    ".github/workflows/python-checks.yml",
    ".github/actions/**",
    "scripts/ci_scope.py",
    "tests/test_ci_scope.py",
    "**/conftest.py",
    "conftest.py",
)
STUDIO_RUNTIME_INPUTS = (
    "runner/__init__.py",
    "runner/enums.py",
    "runner/arrangement/__init__.py",
    "runner/arrangement/audio.py",
    "runner/arrangement/free_render.py",
    "runner/arrangement/parsers.py",
    "runner/arrangement/performance.py",
    "runner/arrangement/picked_guitar.py",
    "runner/arrangement/schemas.py",
    "runner/arrangement/studio_tools.py",
)
STUDIO_SCRIPTS = (
    "scripts/studio_*.py",
    "scripts/export_openapi.py",
    "scripts/convert_saved_arrangement.py",
)


@dataclass
class Scope:
    python: bool = False
    studio: bool = False
    database: bool = False
    tests: set[str] = field(default_factory=set)

    def outputs(self) -> dict[str, str]:
        return {
            "python": str(self.python).lower(),
            "studio": str(self.studio).lower(),
            "database": str(self.database).lower(),
            "tests": json.dumps(sorted(self.tests)),
        }


def matches(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatchcase(path, pattern) for pattern in patterns)


def select_scope(paths: list[str] | None, root: Path) -> Scope:
    root_tests = {p.relative_to(root).as_posix() for p in root.glob("tests/test_*.py")}
    evaluation = {p for p in root_tests if Path(p).name in EVALUATION_TESTS}
    studio = {p for p in root_tests if Path(p).name in STUDIO_TESTS}
    runtime = root_tests - evaluation - studio
    experiments = {
        p.relative_to(root).as_posix() for p in root.glob("experiments/**/test_*.py")
    }
    if paths is None or any(matches(p, SHARED_INPUTS) for p in paths):
        return Scope(True, True, True, root_tests | experiments)

    scope = Scope()
    for path in paths:
        if path.endswith(".md"):
            continue
        is_python = path.endswith((".py", ".pyi"))
        scope.python |= is_python
        if path.startswith("client/"):
            scope.studio = True
        elif path.startswith("studio/") or path == "alembic.ini":
            scope.python = scope.studio = scope.database = True
            scope.tests |= studio
        elif matches(path, STUDIO_SCRIPTS):
            scope.python = scope.studio = True
            scope.tests |= studio
        elif path.startswith("runner/"):
            scope.python = True
            scope.tests |= runtime
            if (
                not path.startswith("runner/arrangement/")
                and path != "runner/arranger.py"
            ):
                scope.tests |= evaluation
            if matches(path, STUDIO_RUNTIME_INPUTS):
                scope.studio = True
                scope.tests |= studio
        elif path.startswith("evals/"):
            scope.python = True
            scope.tests |= evaluation
        elif path in root_tests:
            scope.tests.add(path)
        elif path.startswith("tests/fixtures/studio/"):
            scope.python = True
            scope.tests |= studio
        elif path.startswith("tests/fixtures/transcription/"):
            scope.python = True
            scope.tests |= evaluation
        elif path.startswith("tests/fixtures/arrangement_extraction/"):
            scope.python = True
            scope.tests |= runtime
        elif path.startswith("tests/"):
            scope.python = True
            scope.tests |= root_tests
        elif path.startswith("scripts/") and is_python:
            scope.tests |= runtime
        elif path.startswith("experiments/"):
            scope.python = True
            scope.tests |= experiments
        elif is_python:
            scope.tests |= root_tests
    return scope


def changed_paths(base: str, head: str, event: str) -> list[str] | None:
    if event == "workflow_dispatch" or not base or set(base) == {"0"}:
        return None
    revisions = [f"{base}...{head}"] if event == "pull_request" else [base, head]
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", "--no-renames", "-z", *revisions, "--"],
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError:
        return None
    return [os.fsdecode(p) for p in result.stdout.split(b"\0") if p]


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    paths = changed_paths(
        os.environ.get("DIFF_BASE", ""),
        os.environ.get("DIFF_HEAD", "HEAD"),
        os.environ.get("DIFF_EVENT", ""),
    )
    outputs = select_scope(paths, root).outputs()
    print(json.dumps(outputs, indent=2))
    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8") as stream:
            for key, value in outputs.items():
                stream.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
