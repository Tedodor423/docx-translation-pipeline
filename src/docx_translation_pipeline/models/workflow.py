from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from pydantic import Field

from docx_translation_pipeline import SCHEMA_VERSION, __version__

from ..core.enums import CheckpointStatus, RunStatus, StageName
from ..core.types import JsonDict, PipelineBaseModel


def utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


class ArtifactRef(PipelineBaseModel):
    path: Path
    media_type: str
    description: str | None = None
    record_count: int | None = None
    sha256: str | None = None


class BaseArtifact(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    artifact_type: str
    stage_name: StageName
    doc_id: str | None = None
    artifact_dir: Path | None = None
    files: list[ArtifactRef] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)


class PackageLoadArtifact(BaseArtifact):
    artifact_type: str = "package_load"
    stage_name: StageName = StageName.LOAD_PACKAGE
    source_docx: Path | None = None
    source_docx_sha256: str | None = None
    package_size_bytes: int | None = None
    entry_count: int = 0
    entries_manifest: ArtifactRef | None = None
    package_snapshot: ArtifactRef | None = None


class PartDiscoveryArtifact(BaseArtifact):
    artifact_type: str = "part_discovery"
    stage_name: StageName = StageName.DISCOVER_PARTS
    part_count: int = 0
    relevant_part_count: int = 0
    parts_manifest: ArtifactRef | None = None


class ExtractionArtifact(BaseArtifact):
    artifact_type: str = "extraction"
    stage_name: StageName = StageName.EXTRACT_CONTENT
    item_count: int = 0
    translatable_count: int = 0
    protected_count: int = 0
    ambiguous_count: int = 0
    nodes: ArtifactRef | None = None
    summary: ArtifactRef | None = None


class SegmentationArtifact(BaseArtifact):
    artifact_type: str = "segmentation"
    stage_name: StageName = StageName.SEGMENT_PROTECT
    segment_count: int = 0
    token_count: int = 0
    review_segment_count: int = 0
    segments: ArtifactRef | None = None
    tokens: ArtifactRef | None = None
    summary: ArtifactRef | None = None


class ContextArtifact(BaseArtifact):
    artifact_type: str = "context"
    stage_name: StageName = StageName.BUILD_CONTEXT
    context_count: int = 0
    contexts: ArtifactRef | None = None
    summary: ArtifactRef | None = None
    resources: ArtifactRef | None = None


class TranslationArtifact(BaseArtifact):
    artifact_type: str = "translation"
    stage_name: StageName = StageName.TRANSLATE
    segment_count: int = 0
    batch_count: int = 0
    prompt_count: int = 0
    attempt_count: int = 0
    review_segment_count: int = 0
    dry_run: bool = False
    request: ArtifactRef | None = None
    prompts: ArtifactRef | None = None
    attempts: ArtifactRef | None = None
    result: ArtifactRef | None = None
    summary: ArtifactRef | None = None


class ReinsertionArtifact(BaseArtifact):
    artifact_type: str = "reinsertion"
    stage_name: StageName = StageName.REINSERT
    updated_part_count: int = 0
    reinserted_segment_count: int = 0
    skipped_segment_count: int = 0
    review_segment_count: int = 0
    package_overlay: ArtifactRef | None = None
    segment_actions: ArtifactRef | None = None
    outcome_report: ArtifactRef | None = None
    review_table: ArtifactRef | None = None
    retry_attempts: ArtifactRef | None = None
    retry_report: ArtifactRef | None = None
    report: ArtifactRef | None = None


class ValidationArtifact(BaseArtifact):
    artifact_type: str = "validation"
    stage_name: StageName = StageName.VALIDATE
    issue_count: int = 0
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    report: ArtifactRef | None = None
    issues: ArtifactRef | None = None
    summary_text: ArtifactRef | None = None


class ExportArtifact(BaseArtifact):
    artifact_type: str = "export"
    stage_name: StageName = StageName.EXPORT
    modified_part_count: int = 0
    untouched_parts_count: int = 0
    acceptance_blocked: bool = False
    release_ready: bool = False
    output_docx: Path | None = None
    output_docx_sha256: str | None = None
    report: ArtifactRef | None = None


class StageCheckpoint(PipelineBaseModel):
    stage_name: StageName
    status: CheckpointStatus = CheckpointStatus.PENDING
    started_at: datetime | None = None
    completed_at: datetime | None = None
    artifact_manifest_path: Path | None = None
    error_type: str | None = None
    error_message: str | None = None


class RunManifest(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    run_id: str
    status: RunStatus = RunStatus.PENDING
    config_path: Path
    config_snapshot_path: Path | None = None
    working_dir: Path
    output_dir: Path
    run_dir: Path
    doc_id: str | None = None
    selected_stages: list[StageName] = Field(default_factory=list)
    checkpoints: list[StageCheckpoint] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    metadata: JsonDict = Field(default_factory=dict)

    def checkpoint_for(self, stage_name: StageName) -> StageCheckpoint | None:
        for checkpoint in self.checkpoints:
            if checkpoint.stage_name == stage_name:
                return checkpoint
        return None

    def upsert_checkpoint(self, checkpoint: StageCheckpoint) -> None:
        for index, existing in enumerate(self.checkpoints):
            if existing.stage_name == checkpoint.stage_name:
                self.checkpoints[index] = checkpoint
                self.updated_at = utc_now()
                return
        self.checkpoints.append(checkpoint)
        self.updated_at = utc_now()
