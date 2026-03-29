from __future__ import annotations

from pathlib import Path

import pytest

from docx_translation_pipeline.package import PackageLoader, PartDiscoveryService
from tests.docx_samples import write_candidate_docx


def test_package_loader_reads_docx_and_exposes_xml_parts(tmp_path: Path) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "minimal.docx")
    package = PackageLoader().open(docx_path)

    assert package.source_path == docx_path.resolve()
    assert package.package_bytes == docx_path.read_bytes()
    assert package.entry_count == 9
    assert package.doc_id == package.source_sha256

    document_part = package.get_part("word/document.xml")
    assert document_part.root_local_name == "document"
    assert document_part.role.value == "document"
    assert document_part.is_relevant_text_part is True

    xml_root = package.read_xml_root("word/document.xml")
    assert xml_root.tag.endswith("document")
    assert package.read_xml_tree("word/document.xml").getroot().tag == xml_root.tag

    relevant_parts = {part.part_name for part in package.relevant_text_parts()}
    assert relevant_parts == {
        "word/document.xml",
        "word/header1.xml",
        "word/footer1.xml",
        "word/footnotes.xml",
        "word/endnotes.xml",
        "word/comments.xml",
    }


def test_part_discovery_artifacts_capture_relevant_parts(tmp_path: Path) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "minimal.docx")
    loader = PackageLoader()
    package = loader.open(docx_path)
    discovery = PartDiscoveryService()

    load_artifact = loader.build_load_artifact(package, tmp_path / "work" / "documents" / package.doc_id / "01_load_package")
    discovery_artifact = discovery.build_discovery_artifact(
        package,
        tmp_path / "work" / "documents" / package.doc_id / "02_discover_parts",
    )

    assert load_artifact.entry_count == 9
    assert load_artifact.package_snapshot is not None
    assert load_artifact.package_snapshot.path.exists()
    assert load_artifact.entries_manifest is not None
    assert load_artifact.entries_manifest.path.exists()

    assert discovery_artifact.part_count == 9
    assert discovery_artifact.relevant_part_count == 6
    assert discovery_artifact.parts_manifest is not None
    assert discovery_artifact.parts_manifest.path.exists()
    assert "heuristic_note" in discovery_artifact.metadata
