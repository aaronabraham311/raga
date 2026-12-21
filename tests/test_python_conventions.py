from pathlib import Path

import pytest

from scripts.check_python_conventions import check_file


@pytest.mark.parametrize(
    ("filename", "source", "expected"),
    [
        ("__init__.py", "", []),
        ("__init__.py", "\n  \n", []),
        (
            "__init__.py",
            "\n# Package exports\n",
            [(2, "package initializer must be empty")],
        ),
        (
            "__init__.py",
            "from runner.enums import ErrorCode\n",
            [(1, "package initializer must be empty")],
        ),
        ("module.py", '"""Module description."""\n', [(1, "module docstring")]),
        ("module.py", 'def run():\n    """Function description."""\n', []),
        (
            "models.py",
            "from enum import StrEnum\nclass Status(StrEnum):\n    DONE = 'done'\n",
            [(2, "string enum must be defined in enums.py")],
        ),
        (
            "models.py",
            "import enum as e\nclass Status(e.StrEnum):\n    DONE = 'done'\n",
            [(2, "string enum must be defined in enums.py")],
        ),
        (
            "enums.py",
            "from enum import StrEnum as StringEnum\nclass Status(StringEnum):\n    DONE = 'done'\n",
            [],
        ),
        (
            "enums.py",
            "from enum import Enum\nclass Status(str, Enum):\n    DONE = 'done'\n",
            [(2, "use StrEnum for string enums")],
        ),
        (
            "models.py",
            "from enum import IntEnum\nclass Status(IntEnum):\n    DONE = 1\n",
            [],
        ),
        (
            "schemas.py",
            "from typing import Literal\nclass Model:\n    task: Literal['chords']\n",
            [(3, "use an enum member in schema Literal")],
        ),
        (
            "schemas.py",
            "from typing import Literal as L\ntype Task = L['chords', 'melody']\n",
            [
                (2, "use an enum member in schema Literal"),
                (2, "use an enum member in schema Literal"),
            ],
        ),
        (
            "schemas.py",
            "import typing as t\nclass Model:\n    task: list[t.Literal['chords']]\n",
            [(3, "use an enum member in schema Literal")],
        ),
        (
            "schemas.py",
            "from typing_extensions import Literal\nclass Model:\n    task: Literal['chords']\n",
            [(3, "use an enum member in schema Literal")],
        ),
        (
            "schemas.py",
            "from typing import Literal\nclass Model:\n    task: Literal[Task.CHORDS]\n    version: Literal[1]\n    name: str = Field(pattern='^[a-z]+$')\n    metadata: Annotated[str, 'description']\n",
            [],
        ),
        ("tests.py", "from typing import Literal\ntype Task = Literal['chords']\n", []),
        (
            "schemas.py",
            "def parse_result(raw_json):\n    return raw_json\n",
            [(1, "parsing function belongs in parsers.py")],
        ),
        (
            "schemas.py",
            "class Model:\n    async def _parse(self):\n        pass\n",
            [(2, "parsing function belongs in parsers.py")],
        ),
        (
            "schemas.py",
            "from json import loads as decode\ndef read(raw):\n    return decode(raw)\n",
            [(3, "JSON parsing belongs in parsers.py")],
        ),
        (
            "schemas.py",
            "def read(raw):\n    return Model.model_validate_json(raw)\n",
            [(2, "JSON parsing belongs in parsers.py")],
        ),
        (
            "schemas.py",
            "def read(raw):\n    return adapter.validate_json(raw)\n",
            [(2, "JSON parsing belongs in parsers.py")],
        ),
        (
            "schemas.py",
            "def _validate_timeline(events):\n    raise ValueError('invalid interval')\n",
            [],
        ),
        (
            "parsers.py",
            "import json\ndef parse_result(raw):\n    return json.loads(raw)\n",
            [],
        ),
    ],
)
def test_python_conventions(
    tmp_path: Path, filename: str, source: str, expected: list[tuple[int, str]]
) -> None:
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    assert check_file(path) == expected
