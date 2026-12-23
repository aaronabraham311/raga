import argparse
import json
from pathlib import Path

from studio.api import create_app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("client/openapi.json"))
    arguments = parser.parse_args()
    schema = json.dumps(create_app().openapi(), indent=2, sort_keys=True) + "\n"
    arguments.output.write_text(schema, encoding="utf-8")


if __name__ == "__main__":
    main()
