from __future__ import annotations

from pathlib import Path

from ..core.enums import CheckpointStatus, RunStatus, StageName
from ..models import RunManifest, StageCheckpoint, utc_now


def start_checkpoint(manifest: RunManifest, stage_name: StageName) -> StageCheckpoint:
    checkpoint = manifest.checkpoint_for(stage_name) or StageCheckpoint(stage_name=stage_name)
    checkpoint.status = CheckpointStatus.RUNNING
    checkpoint.started_at = utc_now()
    checkpoint.completed_at = None
    checkpoint.error_type = None
    checkpoint.error_message = None
    checkpoint.artifact_manifest_path = None
    manifest.status = RunStatus.RUNNING
    manifest.upsert_checkpoint(checkpoint)
    return checkpoint


def complete_checkpoint(
    manifest: RunManifest,
    stage_name: StageName,
    *,
    artifact_manifest_path: Path | None = None,
) -> StageCheckpoint:
    checkpoint = manifest.checkpoint_for(stage_name) or StageCheckpoint(stage_name=stage_name)
    checkpoint.status = CheckpointStatus.COMPLETED
    checkpoint.completed_at = utc_now()
    checkpoint.artifact_manifest_path = artifact_manifest_path
    manifest.upsert_checkpoint(checkpoint)
    return checkpoint


def fail_checkpoint(manifest: RunManifest, stage_name: StageName, exc: Exception) -> StageCheckpoint:
    checkpoint = manifest.checkpoint_for(stage_name) or StageCheckpoint(stage_name=stage_name)
    checkpoint.status = CheckpointStatus.FAILED
    checkpoint.completed_at = utc_now()
    checkpoint.error_type = exc.__class__.__name__
    checkpoint.error_message = str(exc)
    manifest.status = RunStatus.FAILED
    manifest.upsert_checkpoint(checkpoint)
    return checkpoint
