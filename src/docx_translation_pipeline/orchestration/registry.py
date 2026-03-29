from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from ..core.enums import StageName, all_stage_names
from ..stages import (
    BaseStage,
    BuildContextStage,
    DiscoverPartsStage,
    ExportStage,
    ExtractContentStage,
    LoadPackageStage,
    ReinsertStage,
    SegmentProtectStage,
    TranslateStage,
    ValidateStage,
)


StageFactory = Callable[[], BaseStage]


@dataclass(frozen=True, slots=True)
class StageDefinition:
    name: StageName
    order: int
    description: str
    factory: StageFactory
    dependencies: tuple[StageName, ...]


class StageRegistry:
    def __init__(self, definitions: Iterable[StageDefinition]) -> None:
        ordered = sorted(definitions, key=lambda item: item.order)
        self._definitions = ordered
        self._by_name = {definition.name: definition for definition in ordered}
        if len(self._definitions) != len(self._by_name):
            raise ValueError("Stage names must be unique.")

    def list(self) -> list[StageDefinition]:
        return list(self._definitions)

    def names(self) -> list[StageName]:
        return [definition.name for definition in self._definitions]

    def get(self, stage_name: StageName) -> StageDefinition:
        return self._by_name[stage_name]

    def create(self, stage_name: StageName) -> BaseStage:
        return self.get(stage_name).factory()

    def between(
        self,
        from_stage: StageName | None = None,
        to_stage: StageName | None = None,
    ) -> list[StageDefinition]:
        ordered_names = self.names()
        start_index = ordered_names.index(from_stage) if from_stage is not None else 0
        end_index = ordered_names.index(to_stage) if to_stage is not None else len(ordered_names) - 1
        if start_index > end_index:
            raise ValueError("from_stage must not come after to_stage.")
        return self._definitions[start_index : end_index + 1]


DEFAULT_STAGE_REGISTRY = StageRegistry(
    [
        StageDefinition(
            name=StageName.LOAD_PACKAGE,
            order=1,
            description=LoadPackageStage.description,
            factory=LoadPackageStage,
            dependencies=LoadPackageStage.dependencies,
        ),
        StageDefinition(
            name=StageName.DISCOVER_PARTS,
            order=2,
            description=DiscoverPartsStage.description,
            factory=DiscoverPartsStage,
            dependencies=DiscoverPartsStage.dependencies,
        ),
        StageDefinition(
            name=StageName.EXTRACT_CONTENT,
            order=3,
            description=ExtractContentStage.description,
            factory=ExtractContentStage,
            dependencies=ExtractContentStage.dependencies,
        ),
        StageDefinition(
            name=StageName.SEGMENT_PROTECT,
            order=4,
            description=SegmentProtectStage.description,
            factory=SegmentProtectStage,
            dependencies=SegmentProtectStage.dependencies,
        ),
        StageDefinition(
            name=StageName.BUILD_CONTEXT,
            order=5,
            description=BuildContextStage.description,
            factory=BuildContextStage,
            dependencies=BuildContextStage.dependencies,
        ),
        StageDefinition(
            name=StageName.TRANSLATE,
            order=6,
            description=TranslateStage.description,
            factory=TranslateStage,
            dependencies=TranslateStage.dependencies,
        ),
        StageDefinition(
            name=StageName.REINSERT,
            order=7,
            description=ReinsertStage.description,
            factory=ReinsertStage,
            dependencies=ReinsertStage.dependencies,
        ),
        StageDefinition(
            name=StageName.VALIDATE,
            order=8,
            description=ValidateStage.description,
            factory=ValidateStage,
            dependencies=ValidateStage.dependencies,
        ),
        StageDefinition(
            name=StageName.EXPORT,
            order=9,
            description=ExportStage.description,
            factory=ExportStage,
            dependencies=ExportStage.dependencies,
        ),
    ]
)

assert DEFAULT_STAGE_REGISTRY.names() == all_stage_names()
