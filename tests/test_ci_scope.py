import ast
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from scripts.ci_scope import changed_paths, select_scope

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("path", "python", "studio", "database", "included", "excluded"),
    [
        ("README.md", False, False, False, None, "tests/test_studio.py"),
        ("skills/raga-build/SKILL.md", False, False, False, None, None),
        ("client/README.md", False, False, False, None, None),
        ("client/app/player.tsx", False, True, False, None, "tests/test_studio.py"),
        ("client/package-lock.json", False, True, False, None, None),
        (
            "evals/transcription.py",
            True,
            False,
            False,
            "tests/test_transcription.py",
            "tests/test_studio.py",
        ),
        (
            "evals/examples/guidance-pilot.json",
            True,
            False,
            False,
            "tests/test_experiment.py",
            "tests/test_arranger.py",
        ),
        (
            "runner/controller.py",
            True,
            False,
            False,
            "tests/test_transcription.py",
            "tests/test_studio.py",
        ),
        (
            "runner/arrangement/model.py",
            True,
            False,
            False,
            "tests/test_arrangement_model.py",
            "tests/test_transcription.py",
        ),
        (
            "runner/arrangement/musical_brief.txt",
            True,
            False,
            False,
            "tests/test_arrangement_runtime.py",
            "tests/test_studio.py",
        ),
        (
            "runner/arrangement/performance.py",
            True,
            True,
            False,
            "tests/test_studio.py",
            "tests/test_transcription.py",
        ),
        ("runner/enums.py", True, True, False, "tests/test_studio.py", None),
        (
            "studio/api.py",
            True,
            True,
            True,
            "tests/test_studio.py",
            "tests/test_batch.py",
        ),
        (
            "studio/migrations/versions/v004.py",
            True,
            True,
            True,
            "tests/test_database.py",
            "tests/test_arranger.py",
        ),
        ("alembic.ini", True, True, True, "tests/test_database.py", None),
        ("scripts/studio_browser.py", True, True, False, "tests/test_studio.py", None),
        ("scripts/export_openapi.py", True, True, False, "tests/test_studio.py", None),
        (
            "tests/test_transcription.py",
            True,
            False,
            False,
            "tests/test_transcription.py",
            "tests/test_studio.py",
        ),
        (
            "tests/fixtures/transcription/listening.json",
            True,
            False,
            False,
            "tests/test_transcription.py",
            "tests/test_studio.py",
        ),
        (
            "tests/fixtures/studio/library_v1.sql",
            True,
            False,
            False,
            "tests/test_database.py",
            "tests/test_transcription.py",
        ),
        (
            "experiments/audio-guitar/raga/cli.py",
            True,
            False,
            False,
            "experiments/audio-guitar/tests/test_baseline.py",
            "tests/test_studio.py",
        ),
    ],
)
def test_area_selection(path, python, studio, database, included, excluded):
    scope = select_scope([path], ROOT)
    assert (scope.python, scope.studio, scope.database) == (python, studio, database)
    if included:
        assert included in scope.tests
    if excluded:
        assert excluded not in scope.tests


@pytest.mark.parametrize(
    "paths",
    [
        None,
        ["uv.lock"],
        ["pyproject.toml"],
        [".python-version"],
        [".github/workflows/python-checks.yml"],
        ["scripts/ci_scope.py"],
        ["tests/test_ci_scope.py"],
        ["tests/conftest.py"],
    ],
)
def test_shared_inputs_select_all_checks(paths):
    scope = select_scope(paths, ROOT)
    assert scope.python and scope.studio and scope.database
    assert scope.tests == {
        p.relative_to(ROOT).as_posix()
        for p in ROOT.rglob("test_*.py")
        if ".venv" not in p.parts
    }


def test_mixed_changes_union_their_checks():
    scope = select_scope(["evals/score.py", "client/app/page.tsx"], ROOT)
    assert scope.python and scope.studio and not scope.database
    assert "tests/test_chord_scoring.py" in scope.tests
    assert "tests/test_studio.py" not in scope.tests


def test_unit_suites_include_tests_importing_their_area():
    for area in ("evals", "studio"):
        selected = select_scope([f"{area}/schemas.py"], ROOT).tests
        for path in (ROOT / "tests").glob("test_*.py"):
            tree = ast.parse(path.read_text())
            imports = {
                node.module.split(".")[0]
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and node.module and not node.level
            }
            if area in imports:
                assert path.relative_to(ROOT).as_posix() in selected


def test_imported_studio_runtime_dependencies_select_browser_checks():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json, sys; import scripts.studio_browser; import studio.__main__; "
            "print(json.dumps([m.__file__ for name, m in sys.modules.items() "
            "if name == 'runner' or name.startswith('runner.')]))",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    dependencies = json.loads(result.stdout)
    assert dependencies
    for dependency in dependencies:
        path = Path(dependency).relative_to(ROOT).as_posix()
        assert select_scope([path], ROOT).studio, path


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(root: Path) -> str:
    git(root, "add", ".")
    git(
        root,
        "-c",
        "user.name=CI",
        "-c",
        "user.email=ci@example.com",
        "commit",
        "-qm",
        "fixture",
    )
    return git(root, "rev-parse", "HEAD")


def test_real_diff_handles_diverged_pr_base_push_range_and_rename(
    tmp_path, monkeypatch
):
    git(tmp_path, "init", "-q")
    (tmp_path / "initial").write_text("initial")
    initial = commit(tmp_path)
    git(tmp_path, "checkout", "-qb", "feature")
    (tmp_path / "studio").mkdir()
    (tmp_path / "studio/api.py").write_text("print('fixture')\n")
    feature = commit(tmp_path)
    git(tmp_path, "checkout", "-q", "--detach", initial)
    (tmp_path / "README.md").write_text("base branch advanced")
    base = commit(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert changed_paths(base, feature, "pull_request") == ["studio/api.py"]
    assert changed_paths(initial, feature, "push") == ["studio/api.py"]
    git(tmp_path, "checkout", "-q", "feature")
    (tmp_path / "evals").mkdir()
    git(tmp_path, "mv", "studio/api.py", "evals/moved.py")
    renamed = commit(tmp_path)
    paths = changed_paths(feature, renamed, "push")
    assert paths == ["evals/moved.py", "studio/api.py"]
    scope = select_scope(paths, ROOT)
    assert scope.studio and "tests/test_transcription.py" in scope.tests


@pytest.mark.parametrize(
    ("base", "event"),
    [
        ("0" * 40, "push"),
        ("", "push"),
        ("HEAD", "workflow_dispatch"),
        ("missing-ref", "push"),
    ],
)
def test_unknown_diff_selects_all_checks(base, event):
    assert changed_paths(base, "HEAD", event) is None


def test_entry_point_emits_github_outputs(tmp_path):
    output = tmp_path / "outputs"
    result = subprocess.run(
        [sys.executable, "scripts/ci_scope.py"],
        cwd=ROOT,
        env={
            **os.environ,
            "DIFF_EVENT": "workflow_dispatch",
            "GITHUB_OUTPUT": str(output),
        },
        check=True,
        capture_output=True,
        text=True,
    )
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert values == json.loads(result.stdout)
    assert values["python"] == values["studio"] == values["database"] == "true"
    assert "tests/test_ci_scope.py" in json.loads(values["tests"])


@pytest.mark.parametrize(
    ("changes", "python_required", "python", "studio_required", "studio", "success"),
    [
        ("success", "false", "skipped", "false", "skipped", True),
        ("success", "true", "success", "false", "skipped", True),
        ("success", "false", "skipped", "true", "success", True),
        ("success", "true", "success", "true", "success", True),
        ("failure", "false", "skipped", "false", "skipped", False),
        ("cancelled", "true", "success", "true", "success", False),
        ("success", "true", "failure", "false", "skipped", False),
        ("success", "true", "cancelled", "false", "skipped", False),
        ("success", "true", "success", "true", "failure", False),
        ("success", "true", "success", "true", "cancelled", False),
        ("success", "true", "skipped", "false", "skipped", False),
        ("success", "false", "skipped", "true", "skipped", False),
        ("success", "", "skipped", "", "skipped", False),
    ],
)
def test_required_status_runs_actual_workflow_gate(
    changes, python_required, python, studio_required, studio, success
):
    workflow = (ROOT / ".github/workflows/python-checks.yml").read_text()
    gate = textwrap.dedent(workflow.rsplit("        run: |\n", 1)[1])
    result = subprocess.run(
        ["bash", "-e", "-c", gate],
        env={
            **os.environ,
            "CHANGES_RESULT": changes,
            "PYTHON_REQUIRED": python_required,
            "PYTHON_RESULT": python,
            "STUDIO_REQUIRED": studio_required,
            "STUDIO_RESULT": studio,
        },
        capture_output=True,
    )
    assert (result.returncode == 0) == success
