from evals.schemas import SHA256, FrozenFile
from runner.schemas import SchemaModel, VersionedModel


class Study5Case(SchemaModel):
    key: str
    root: str
    case_id: str
    audio_sha256: SHA256


class ReplayExpectation(SchemaModel):
    key: str
    model: str
    metrics: dict[str, float]


class Study5Import(VersionedModel):
    cases: tuple[Study5Case, ...]
    expectations: tuple[ReplayExpectation, ...]
    sources: tuple[FrozenFile, ...]
