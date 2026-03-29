from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from ..exceptions import ArtifactStoreError
from ..models import RunManifest
from .json_io import read_json, write_json


def make_run_id() -> str:
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"run-{timestamp}-{uuid4().hex[:8]}"


def runs_root(working_dir: Path) -> Path:
    return working_dir / "runs"


def run_directory(working_dir: Path, run_id: str) -> Path:
    return runs_root(working_dir) / run_id


def run_manifest_path(working_dir: Path, run_id: str) -> Path:
    return run_directory(working_dir, run_id) / "run_manifest.json"


def config_snapshot_path(working_dir: Path, run_id: str) -> Path:
    return run_directory(working_dir, run_id) / "config.snapshot.json"


def log_file_path(working_dir: Path, run_id: str) -> Path:
    return run_directory(working_dir, run_id) / "logs" / "pipeline.log"


def save_run_manifest(manifest: RunManifest) -> Path:
    target_path = manifest.run_dir / "run_manifest.json"
    write_json(target_path, manifest)
    return target_path


def load_run_manifest(working_dir: Path, run_id: str) -> RunManifest:
    manifest_path = run_manifest_path(working_dir, run_id)
    try:
        raw = read_json(manifest_path)
    except FileNotFoundError as exc:
        raise ArtifactStoreError(f"Run manifest not found: {manifest_path}") from exc
    return RunManifest.model_validate(raw)
