import ast
import subprocess
from pathlib import Path


def imported_names(module: ast.Module) -> dict[str, str]:
    names: dict[str, str] = {}
    for node in module.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    names[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def qualified_name(node: ast.expr, names: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return names.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return f"{qualified_name(node.value, names)}.{node.attr}"
    return ""


def check_file(path: Path) -> list[tuple[int, str]]:
    source = path.read_bytes()
    module = ast.parse(source, filename=str(path))
    violations: list[tuple[int, str]] = []
    if path.name == "__init__.py" and source.strip():
        line = next(i for i, text in enumerate(source.splitlines(), 1) if text.strip())
        violations.append((line, "package initializer must be empty"))

    if ast.get_docstring(module) is not None:
        violations.append((module.body[0].lineno, "module docstring"))

    names = imported_names(module)
    for node in ast.walk(module):
        if isinstance(node, ast.ClassDef):
            bases = {qualified_name(base, names) for base in node.bases}
            if "str" in bases and "enum.Enum" in bases:
                violations.append((node.lineno, "use StrEnum for string enums"))
            if (
                "enum.StrEnum" in bases or {"str", "enum.Enum"} <= bases
            ) and path.stem != "enums":
                violations.append(
                    (node.lineno, "string enum must be defined in enums.py")
                )

        if path.stem != "schemas":
            continue

        if isinstance(node, ast.Subscript) and qualified_name(node.value, names) in {
            "typing.Literal",
            "typing_extensions.Literal",
        }:
            values = (
                node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            )
            for value in values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    violations.append(
                        (value.lineno, "use an enum member in schema Literal")
                    )

        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = node.name.lstrip("_")
            if name == "parse" or name.startswith("parse_"):
                violations.append(
                    (node.lineno, "parsing function belongs in parsers.py")
                )

        if isinstance(node, ast.Call) and (
            qualified_name(node.func, names) in {"json.load", "json.loads"}
            or isinstance(node.func, ast.Attribute)
            and node.func.attr in {"model_validate_json", "validate_json"}
        ):
            violations.append((node.lineno, "JSON parsing belongs in parsers.py"))

    return sorted(violations)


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
        for line, message in check_file(path):
            print(f"{path.relative_to(root)}:{line}: {message}")
            violations += 1

    if violations:
        return 1
    print("Python conventions passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
