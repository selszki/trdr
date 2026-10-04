from collections.abc import Mapping
from datetime import date
from types import MappingProxyType
from decimal import Decimal
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    metric: str
    value: Decimal
    unit: str
    period_end: date
    published_at: AwareDatetime | None = None
    available_at: AwareDatetime
    source_url: str
    label: Literal["fact", "estimate", "hypothesis"]
    provider: str
    source_id: str
    payload_hash: str
    metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def availability_follows_publication(self) -> Self:
        if self.published_at is not None and self.available_at < self.published_at:
            raise ValueError("available_at cannot precede published_at")
        return self


class ResearchNote(BaseModel):
    schema_version: Literal[1] = 1
    instrument_id: str
    thesis: str
    opposing_case: str
    evidence_ids: list[str] = Field(min_length=1)
    created_at: AwareDatetime
    version: int


class StrategyVersion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    strategy_id: str
    version: int
    code_hash: str
    parameters: Mapping[str, str]
    created_at: AwareDatetime

    @field_validator("parameters", mode="after")
    @classmethod
    def freeze_parameters(cls, value: Mapping[str, str]) -> Mapping[str, str]:
        return MappingProxyType(dict(value))

    @field_serializer("parameters")
    def serialize_parameters(self, value: Mapping[str, str]) -> dict[str, str]:
        return dict(value)
