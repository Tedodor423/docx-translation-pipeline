from __future__ import annotations

from pathlib import Path

from pydantic import Field

from docx_translation_pipeline import SCHEMA_VERSION, __version__

from ..core.types import JsonDict, PipelineBaseModel


class PilotSelection(PipelineBaseModel):
    pilot_id: str
    source_docx: Path
    selected_part_names: list[str] = Field(default_factory=list)
    selected_part_roles: list[str] = Field(default_factory=list)
    selected_segment_ids: list[str] = Field(default_factory=list)
    segment_offset: int = 0
    segment_limit: int | None = None
    dry_run: bool = False


class PilotStageStatus(PipelineBaseModel):
    attempted: bool = False
    completed: bool = False
    output_path: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class PilotSummaryReport(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    pilot_id: str
    doc_id: str
    selection: PilotSelection
    working_dir: Path
    output_dir: Path
    extracted_node_count: int = 0
    logical_segment_count: int = 0
    translated_segment_count: int = 0
    skipped_segment_count: int = 0
    problematic_segment_count: int = 0
    initial_problematic_count: int = 0
    recovered_after_retry_count: int = 0
    unresolved_after_retry_count: int = 0
    partial_support_segment_count: int = 0
    unsupported_segment_count: int = 0
    segment_outcome_counts: dict[str, int] = Field(default_factory=dict)
    segment_reason_code_counts: dict[str, int] = Field(default_factory=dict)
    qa_issue_counts_by_severity: dict[str, int] = Field(default_factory=dict)
    qa_issue_counts_by_code: dict[str, int] = Field(default_factory=dict)
    export_status: PilotStageStatus = Field(default_factory=PilotStageStatus)
    artifact_paths: dict[str, str] = Field(default_factory=dict)
    review_artifacts: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
