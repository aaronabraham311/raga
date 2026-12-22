from pydantic import BaseModel, ConfigDict, Field


class ArrangementConfig(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )

    max_actions: int = Field(default=21, gt=0)
    max_output_tokens: int = Field(default=16384, gt=0)
    command_timeout_seconds: int = Field(default=65, gt=0)
    memory_limit_mib: int = Field(default=1536, gt=0)
    cpu_limit: float = Field(default=2.0, gt=0)
    lifetime_seconds: int = Field(default=1800, gt=0)
    single_threaded: bool = True


class ModelConfig(BaseModel):
    model_config = ConfigDict(
        strict=True, extra="forbid", frozen=True, allow_inf_nan=False
    )

    model_id: str = Field(min_length=1)
    provider: str | None = Field(default=None, min_length=1)
    reasoning_effort: str = Field(default="low", min_length=1)
