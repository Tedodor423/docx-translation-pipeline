from __future__ import annotations

import hashlib
from pathlib import Path

from ..core.enums import StageName


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def stable_identifier(*components: str) -> str:
    digest = hashlib.sha256()
    for component in components:
        digest.update(component.encode("utf-8"))
        digest.update(b"\x1f")
    return digest.hexdigest()


def compute_doc_id(source_docx: Path) -> str:
    return sha256_file(source_docx)


def documents_root(working_dir: Path) -> Path:
    return working_dir / "documents"


def document_directory(working_dir: Path, doc_id: str) -> Path:
    return documents_root(working_dir) / doc_id


def stage_directory(document_dir: Path, stage_index: int, stage_name: StageName) -> Path:
    return document_dir / f"{stage_index:02d}_{stage_name.value}"


def stage_manifest_path(document_dir: Path, stage_index: int, stage_name: StageName) -> Path:
    return stage_directory(document_dir, stage_index, stage_name) / "manifest.json"
