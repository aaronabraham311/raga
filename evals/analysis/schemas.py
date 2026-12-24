from pathlib import Path

from pydantic import Field

from runner.schemas import SchemaModel


class Settings(SchemaModel):
    database: Path
    roots: tuple[Path, ...] = Field(min_length=1)
    interval_seconds: float = Field(default=30, ge=1)


class ScanReport(SchemaModel):
    scanned: int = 0
    indexed: int = 0
    unchanged: int = 0
    errors: int = 0
    missing: int = 0
