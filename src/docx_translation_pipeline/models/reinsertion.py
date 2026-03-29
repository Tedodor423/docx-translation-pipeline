from __future__ import annotations

from pydantic import Field

from docx_translation_pipeline import SCHEMA_VERSION, __version__

from ..core.enums import RecommendedAction, ReinsertionStatus, SegmentOutcomeStatus, SupportLevel
from ..core.types import JsonDict, PipelineBaseModel


class ReinsertionSegmentRecord(PipelineBaseModel):
    segment_id: str
    part_name: str
    block_id: str | None = None
    block_xml_path: str | None = None
    support_level: SupportLevel = SupportLevel.FULLY_SUPPORTED
    support_reasons: list[str] = Field(default_factory=list)
    status: ReinsertionStatus
    reason: str
    outcome_status: SegmentOutcomeStatus | None = None
    reason_code: str | None = None
    retriable: bool = False
    recommended_action: RecommendedAction = RecommendedAction.LEAVE_UNCHANGED
    section_chapter_hint: str | None = None
    source_text: str | None = None
    translation_text: str | None = None
    translation_issue_codes: list[str] = Field(default_factory=list)
    token_count: int = 0
    notes: list[str] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)


class ReinsertionSummary(PipelineBaseModel):
    total_segment_count: int = 0
    reinserted_segment_count: int = 0
    skipped_segment_count: int = 0
    review_segment_count: int = 0
    updated_part_count: int = 0
    updated_part_names: list[str] = Field(default_factory=list)
    support_counts_by_level: dict[str, int] = Field(default_factory=dict)
    support_reason_counts: dict[str, int] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class ReinsertionReport(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    doc_id: str
    source_docx: str | None = None
    output_docx: str | None = None
    segments: list[ReinsertionSegmentRecord] = Field(default_factory=list)
    summary: ReinsertionSummary
    metadata: JsonDict = Field(default_factory=dict)


class SegmentOutcomeSummary(PipelineBaseModel):
    total_segment_count: int = 0
    problematic_segment_count: int = 0
    initial_problematic_count: int = 0
    recovered_after_retry_count: int = 0
    unresolved_after_retry_count: int = 0
    retriable_segment_count: int = 0
    outcome_counts: dict[str, int] = Field(default_factory=dict)
    reason_code_counts: dict[str, int] = Field(default_factory=dict)
    recommended_action_counts: dict[str, int] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class SegmentOutcomeReport(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    doc_id: str
    source_docx: str | None = None
    output_docx: str | None = None
    segments: list[ReinsertionSegmentRecord] = Field(default_factory=list)
    summary: SegmentOutcomeSummary
    metadata: JsonDict = Field(default_factory=dict)


class RetrySegmentAttemptRecord(PipelineBaseModel):
    segment_id: str
    attempt_index: int
    request_id: str
    previous_outcome_status: SegmentOutcomeStatus
    previous_reason_code: str
    final_outcome_status: SegmentOutcomeStatus
    final_reason_code: str
    recovered: bool = False
    translation_needs_review: bool = False
    translation_issue_codes: list[str] = Field(default_factory=list)
    translation_text: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class RetryPassSummary(PipelineBaseModel):
    attempts_executed: int = 0
    attempted_segment_count: int = 0
    recovered_segment_count: int = 0
    remaining_review_required_count: int = 0
    hard_blocked_token_integrity_count: int = 0
    hard_blocked_structural_count: int = 0
    notes: list[str] = Field(default_factory=list)


class RetryPassReport(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    doc_id: str
    source_docx: str | None = None
    output_docx: str | None = None
    max_review_retries: int = 0
    attempts: list[RetrySegmentAttemptRecord] = Field(default_factory=list)
    summary: RetryPassSummary
    metadata: JsonDict = Field(default_factory=dict)
