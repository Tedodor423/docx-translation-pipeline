from __future__ import annotations

from pydantic import Field

from docx_translation_pipeline import SCHEMA_VERSION, __version__

from ..core.enums import IssueSeverity, StageName
from ..core.types import JsonDict, PipelineBaseModel
from .document import TextAnchor


class QAIssue(PipelineBaseModel):
    issue_id: str
    severity: IssueSeverity
    code: str
    check_name: str
    heuristic: bool = False
    message: str
    stage_name: StageName = StageName.VALIDATE
    part_name: str | None = None
    segment_id: str | None = None
    anchor: TextAnchor | None = None
    metadata: JsonDict = Field(default_factory=dict)


class QASummary(PipelineBaseModel):
    checked_segment_count: int = 0
    translated_segment_count: int = 0
    needs_review_segment_count: int = 0
    missing_translation_count: int = 0
    skipped_reinsertion_count: int = 0
    review_reinsertion_count: int = 0
    issue_count: int = 0
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    issue_counts_by_code: dict[str, int] = Field(default_factory=dict)
    issue_counts_by_check: dict[str, int] = Field(default_factory=dict)
    issue_counts_by_severity: dict[str, int] = Field(default_factory=dict)
    support_counts_by_level: dict[str, int] = Field(default_factory=dict)
    support_reason_counts: dict[str, int] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class QACoverage(PipelineBaseModel):
    deterministic_checks: list[str] = Field(default_factory=list)
    heuristic_checks: list[str] = Field(default_factory=list)
    unsupported_areas: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class QAReport(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    stage_name: StageName = StageName.VALIDATE
    doc_id: str | None = None
    source_docx: str | None = None
    translated_docx: str | None = None
    summary: QASummary
    coverage: QACoverage
    issues: list[QAIssue] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)
