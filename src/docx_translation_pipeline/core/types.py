from __future__ import annotations

from pathlib import Path
from typing import Any, TypeAlias

from pydantic import BaseModel, ConfigDict

JsonValue: TypeAlias = Any
JsonDict: TypeAlias = dict[str, JsonValue]
PathLike: TypeAlias = str | Path


class PipelineBaseModel(BaseModel):
    """Common strict base model for serializable pipeline contracts."""

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        populate_by_name=True,
        use_enum_values=False,
    )
