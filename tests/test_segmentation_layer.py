from __future__ import annotations

import json
from pathlib import Path

import pytest

from docx_translation_pipeline.cli import main
from docx_translation_pipeline.core.enums import StageName, TokenKind
from docx_translation_pipeline.package import PackageLoader, PartDiscoveryService
from docx_translation_pipeline.storage import read_json, read_jsonl
from docx_translation_pipeline.text import CandidateNodeExtractor, SegmentationService
from tests.docx_samples import write_candidate_docx, write_pipeline_test_config


def _segment_sample(tmp_path: Path):
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "sample.docx")
    package = PackageLoader().open(docx_path)
    parts = PartDiscoveryService().relevant_parts(package)
    extraction = CandidateNodeExtractor().extract(package=package, parts=parts)
    segmentation = SegmentationService().segment(
        package=package,
        items=extraction.items,
        extraction_summary=extraction.summary,
    )
    return package, extraction, segmentation


def test_segmentation_service_builds_expected_segments_and_tokens(tmp_path: Path) -> None:
    _package, extraction, segmentation = _segment_sample(tmp_path)

    assert extraction.summary.item_count == 22
    assert segmentation.summary.logical_segment_count == 16
    assert segmentation.summary.token_count == 14
    assert segmentation.summary.review_segment_count == 1
    assert segmentation.summary.non_translatable_segment_count == 4
    assert segmentation.summary.token_counts_by_type == {
        "abbreviation": 1,
        "bookmark_end": 1,
        "bookmark_start": 1,
        "field_begin": 1,
        "field_end": 1,
        "field_separator": 1,
        "hyperlink_end": 1,
        "hyperlink_start": 1,
        "line_break": 1,
        "protected_identifier": 4,
        "tab": 1,
    }

    main_segment = next(segment for segment in segmentation.segments if segment.plain_source_text == "Mainbodytext")
    assert len(main_segment.source_item_ids) == 3
    assert main_segment.source_text_with_tokens == "Mainbodytext"
    assert main_segment.previous_segment_id is None
    assert main_segment.next_segment_id is not None

    hyperlink_segment = next(segment for segment in segmentation.segments if segment.plain_source_text == "External link")
    assert [token.kind for token in hyperlink_segment.tokens] == [
        TokenKind.HYPERLINK_START,
        TokenKind.HYPERLINK_END,
    ]
    assert hyperlink_segment.source_text_with_tokens == (
        "{{HYPERLINK_START_0001}}External link{{HYPERLINK_END_0002}}"
    )
    assert hyperlink_segment.tokens[0].source_item_ids == hyperlink_segment.source_item_ids

    field_segment = next(
        segment for segment in segmentation.segments if segment.plain_source_text == "Displayed ref text"
    )
    assert [token.kind for token in field_segment.tokens] == [
        TokenKind.FIELD_BEGIN,
        TokenKind.FIELD_SEPARATOR,
        TokenKind.FIELD_END,
    ]
    assert field_segment.source_text_with_tokens == (
        "{{FIELD_BEGIN_0001}}{{FIELD_SEPARATOR_0002}}Displayed ref text{{FIELD_END_0003}}"
    )

    bookmark_segment = next(
        segment for segment in segmentation.segments if segment.plain_source_text == "Bookmarked text"
    )
    assert [token.kind for token in bookmark_segment.tokens] == [
        TokenKind.BOOKMARK_START,
        TokenKind.BOOKMARK_END,
    ]
    assert bookmark_segment.source_text_with_tokens == (
        "{{BOOKMARK_START_0001}}Bookmarked text{{BOOKMARK_END_0002}}"
    )

    break_segment = next(
        segment for segment in segmentation.segments if segment.plain_source_text == "Line one\nLine two\tTabbed"
    )
    assert [token.kind for token in break_segment.tokens] == [TokenKind.LINE_BREAK, TokenKind.TAB]
    assert break_segment.source_text_with_tokens == "Line one{{BR_0001}}Line two{{TAB_0002}}Tabbed"

    abbreviation_segment = next(segment for segment in segmentation.segments if segment.plain_source_text == "ETCS")
    assert abbreviation_segment.is_translatable is False
    assert [token.kind for token in abbreviation_segment.tokens] == [TokenKind.ABBREVIATION]
    assert abbreviation_segment.tokens[0].anchor_xml_paths

    review_segment = next(segment for segment in segmentation.segments if "AB12" in segment.plain_source_text)
    assert review_segment.requires_review is True
    assert any("ambiguous" in warning.lower() for warning in review_segment.warnings)


def test_pipeline_run_to_segment_protect_completes(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    config_path = write_pipeline_test_config(tmp_path)
    exit_code = main(["run", "--config", str(config_path), "--to-stage", "segment_protect", "--run-id", "to-segment"])
    captured = capsys.readouterr()

    manifest_path = tmp_path / "work" / "runs" / "to-segment" / "run_manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    segment_dir = (
        tmp_path
        / "work"
        / "documents"
        / manifest_data["doc_id"]
        / "04_segment_protect"
    )

    assert exit_code == 0
    assert manifest_data["status"] == "completed"
    assert [checkpoint["stage_name"] for checkpoint in manifest_data["checkpoints"]] == [
        StageName.LOAD_PACKAGE.value,
        StageName.DISCOVER_PARTS.value,
        StageName.EXTRACT_CONTENT.value,
        StageName.SEGMENT_PROTECT.value,
    ]
    assert len(read_jsonl(segment_dir / "segments.jsonl")) == 16
    assert len(read_jsonl(segment_dir / "tokens.jsonl")) == 14
    assert read_json(segment_dir / "summary.json")["review_segment_count"] == 1
