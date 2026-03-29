from __future__ import annotations

from docx_translation_pipeline.core.enums import StageName
from docx_translation_pipeline.orchestration import DEFAULT_STAGE_REGISTRY


def test_stage_registry_names_are_stable() -> None:
    assert DEFAULT_STAGE_REGISTRY.names() == [
        StageName.LOAD_PACKAGE,
        StageName.DISCOVER_PARTS,
        StageName.EXTRACT_CONTENT,
        StageName.SEGMENT_PROTECT,
        StageName.BUILD_CONTEXT,
        StageName.TRANSLATE,
        StageName.REINSERT,
        StageName.VALIDATE,
        StageName.EXPORT,
    ]


def test_stage_dependencies_are_declared() -> None:
    extract_definition = DEFAULT_STAGE_REGISTRY.get(StageName.EXTRACT_CONTENT)
    segment_definition = DEFAULT_STAGE_REGISTRY.get(StageName.SEGMENT_PROTECT)
    validate_definition = DEFAULT_STAGE_REGISTRY.get(StageName.VALIDATE)

    assert extract_definition.dependencies == (StageName.LOAD_PACKAGE, StageName.DISCOVER_PARTS)
    assert segment_definition.dependencies == (StageName.LOAD_PACKAGE, StageName.EXTRACT_CONTENT)
    assert validate_definition.dependencies == (StageName.LOAD_PACKAGE, StageName.REINSERT, StageName.TRANSLATE)
