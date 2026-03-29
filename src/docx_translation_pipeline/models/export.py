from __future__ import annotations

from pydantic import Field

from docx_translation_pipeline import SCHEMA_VERSION, __version__

from ..core.types import JsonDict, PipelineBaseModel


class ExportReport(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    doc_id: str | None = None
    source_docx: str | None = None
    rebuilt_docx: str | None = None
    output_docx: str | None = None
    exported: bool = False
    release_ready: bool = False
    acceptance_blocked: bool = False
    modified_parts: list[str] = Field(default_factory=list)
    modified_part_count: int = 0
    untouched_parts_count: int = 0
    skipped_segment_count: int = 0
    review_segment_count: int = 0
    support_counts_by_level: dict[str, int] = Field(default_factory=dict)
    support_reason_counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)
