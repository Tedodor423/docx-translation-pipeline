from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from ..core.enums import StageName
from ..exceptions import StageNotImplementedError
from ..models import PipelineConfig, RunManifest


@dataclass(slots=True)
class StageContext:
    config: PipelineConfig
    config_path: Path
    run_manifest: RunManifest
    stage_name: StageName
    working_dir: Path
    output_dir: Path
    run_dir: Path
    dependencies: Mapping[StageName, Any] = field(default_factory=dict)


class BaseStage(ABC):
    name: StageName
    dependencies: tuple[StageName, ...] = ()
    description: str = ""

    @abstractmethod
    def run(self, context: StageContext) -> Any:
        raise NotImplementedError

    def not_implemented(self, detail: str | None = None) -> StageNotImplementedError:
        message = detail or f"Stage '{self.name.value}' is defined but not implemented yet."
        return StageNotImplementedError(message)
