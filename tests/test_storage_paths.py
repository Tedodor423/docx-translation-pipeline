from __future__ import annotations

import hashlib
from pathlib import Path

from docx_translation_pipeline.core.enums import StageName
from docx_translation_pipeline.storage import compute_doc_id, document_directory, stage_directory, stable_identifier


def test_compute_doc_id_matches_sha256(tmp_path: Path) -> None:
    source_docx = tmp_path / "manual.docx"
    source_docx.write_bytes(b"docx-binary")

    expected = hashlib.sha256(b"docx-binary").hexdigest()
    assert compute_doc_id(source_docx) == expected


def test_stage_directory_layout_is_deterministic(tmp_path: Path) -> None:
    doc_id = stable_identifier("doc")
    doc_dir = document_directory(tmp_path / "work", doc_id)

    assert stage_directory(doc_dir, 2, StageName.DISCOVER_PARTS) == (
        tmp_path / "work" / "documents" / doc_id / "02_discover_parts"
    )
