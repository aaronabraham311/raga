import ast
import subprocess
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    files = subprocess.run(
        ["ruff", "check", "--show-files", "."],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()

    violations = 0
    for filename in files:
        path = Path(filename)
        if path.suffix not in {".py", ".pyi"}:
            continue
        module = ast.parse(path.read_bytes(), filename=str(path))
        if ast.get_docstring(module) is not None:
            print(f"{path.relative_to(root)}:{module.body[0].lineno}: module docstring")
            violations += 1

    if violations:
        return 1
    print("No module docstrings found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
