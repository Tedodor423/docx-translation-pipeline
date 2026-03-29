from __future__ import annotations

import json
from pathlib import Path

import pytest

from docx_translation_pipeline.cli import main
from docx_translation_pipeline.core.enums import ContainerKind, ExtractionDisposition, StageName
from docx_translation_pipeline.package import PackageLoader, PartDiscoveryService
from docx_translation_pipeline.storage import read_jsonl
from docx_translation_pipeline.text import CandidateNodeClassifier, CandidateNodeExtractor
from tests.docx_samples import write_candidate_docx, write_pipeline_test_config


def test_candidate_classifier_exact_matches() -> None:
    classifier = CandidateNodeClassifier()

    assert classifier.classify("HV13.1").disposition == ExtractionDisposition.PROTECTED
    assert classifier.classify("-B750").disposition == ExtractionDisposition.PROTECTED
    assert classifier.classify("P001").disposition == ExtractionDisposition.PROTECTED
    assert classifier.classify("1234").disposition == ExtractionDisposition.PROTECTED
    assert classifier.classify("ETCS").disposition == ExtractionDisposition.PROTECTED
    assert classifier.classify("AB12").disposition == ExtractionDisposition.AMBIGUOUS
    assert classifier.classify("ETCS zařízení").disposition == ExtractionDisposition.TRANSLATABLE


def test_candidate_extractor_yields_expected_nodes(tmp_path: Path) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "sample.docx")
    package = PackageLoader().open(docx_path)
    parts = PartDiscoveryService().relevant_parts(package)

    extractor = CandidateNodeExtractor()
    first = extractor.extract(package=package, parts=parts)
    second = extractor.extract(package=package, parts=parts)

    assert first.summary.item_count == 22
    assert first.summary.translatable_count == 16
    assert first.summary.protected_count == 5
    assert first.summary.ambiguous_count == 1
    assert first.summary.skipped_whitespace_count == 1
    assert first.summary.skipped_non_visible_count == 1
    assert first.summary.skipped_unsupported_context_count == 0

    first_items = list(first.items)
    second_items = list(second.items)
    assert [item.item_id for item in first_items] == [item.item_id for item in second_items]

    raw_texts = [item.raw_text for item in first_items]
    assert raw_texts[:3] == ["Main", "body", "text"]
    assert "Deleted text" not in raw_texts
    assert "Comment text" not in raw_texts
    assert "Displayed ref text" in raw_texts

    protected = {
        item.raw_text: item.classification
        for item in first_items
        if item.raw_text in {"HV13.1", "ETCS", "-B750", "P001", "1234"}
    }
    assert protected == {
        "HV13.1": ExtractionDisposition.PROTECTED,
        "ETCS": ExtractionDisposition.PROTECTED,
        "-B750": ExtractionDisposition.PROTECTED,
        "P001": ExtractionDisposition.PROTECTED,
        "1234": ExtractionDisposition.PROTECTED,
    }

    ambiguous = next(item for item in first_items if item.raw_text == "AB12")
    assert ambiguous.classification == ExtractionDisposition.AMBIGUOUS
    assert ambiguous.is_translatable_candidate is False

    mixed = next(item for item in first_items if item.raw_text == "ETCS zařízení")
    assert mixed.classification == ExtractionDisposition.TRANSLATABLE
    assert mixed.is_translatable_candidate is True

    hyperlink = next(item for item in first_items if item.raw_text == "External link")
    assert hyperlink.metadata.in_hyperlink is True
    assert hyperlink.anchor.hyperlink is not None
    assert hyperlink.anchor.hyperlink.is_external is True
    assert hyperlink.anchor.hyperlink.target == "https://example.invalid/"

    cell_item = next(item for item in first_items if item.raw_text == "Cell text")
    assert cell_item.parent_block_type == ContainerKind.TABLE_CELL
    assert cell_item.anchor.table_position == [0, 0, 0]
    assert cell_item.metadata.in_table is True

    header_item = next(item for item in first_items if item.part_name == "word/header1.xml")
    assert header_item.raw_text == "Header title"
    assert header_item.part_role.value == "header"

    footnote_item = next(item for item in first_items if item.part_name == "word/footnotes.xml")
    assert footnote_item.raw_text == "Footnote text"

    bookmarked = next(item for item in first_items if item.raw_text == "Bookmarked text")
    assert bookmarked.metadata.paragraph_xml_path is not None

    line_two = next(item for item in first_items if item.raw_text == "Line two")
    assert line_two.metadata.run_index_in_paragraph == 1


def test_pipeline_run_to_extract_content_completes(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    config_path = write_pipeline_test_config(tmp_path)
    exit_code = main(["run", "--config", str(config_path), "--to-stage", "extract_content", "--run-id", "to-extract"])
    captured = capsys.readouterr()

    manifest_path = tmp_path / "work" / "runs" / "to-extract" / "run_manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    nodes_path = (
        tmp_path
        / "work"
        / "documents"
        / manifest_data["doc_id"]
        / "03_extract_content"
        / "candidate_nodes.jsonl"
    )

    assert exit_code == 0
    assert manifest_data["status"] == "completed"
    assert [checkpoint["stage_name"] for checkpoint in manifest_data["checkpoints"]] == [
        StageName.LOAD_PACKAGE.value,
        StageName.DISCOVER_PARTS.value,
        StageName.EXTRACT_CONTENT.value,
    ]
    assert nodes_path.exists()
    assert len(read_jsonl(nodes_path)) == 22
