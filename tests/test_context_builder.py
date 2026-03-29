from __future__ import annotations

import json
from pathlib import Path

import pytest

from docx_translation_pipeline.cli import main
from docx_translation_pipeline.models import Segment, load_pipeline_config
from docx_translation_pipeline.package import PackageLoader, PartDiscoveryService
from docx_translation_pipeline.storage import read_json, read_jsonl
from docx_translation_pipeline.text import (
    CandidateNodeExtractor,
    ContextBuilderService,
    SegmentationService,
    TerminologyResourceLoader,
)
from tests.docx_samples import write_candidate_docx, write_pipeline_test_config


def _build_segments_from_sample(tmp_path: Path):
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


def test_terminology_loader_supports_json_tsv_and_csv(tmp_path: Path) -> None:
    glossary_path = tmp_path / "terminology.json"
    protected_path = tmp_path / "protected.tsv"
    abbreviations_path = tmp_path / "abbreviations.csv"

    glossary_path.write_text(
        """
{
  "entries": [
    {
      "source": "Displayed ref text",
      "target": "Показан референтен текст",
      "note": "JSON glossary test entry."
    }
  ]
}
""".strip(),
        encoding="utf-8",
    )
    protected_path.write_text(
        """
term\tpreserve_reason\tnotes\tcase_sensitive
P001\tScreen labels must remain unchanged.\tTSV protected-term test entry.\ttrue
""".strip(),
        encoding="utf-8",
    )
    abbreviations_path.write_text(
        """
source,target,preserve,notes,case_sensitive
AB12,АБ12,false,CSV abbreviation mapping test entry.,true
""".strip(),
        encoding="utf-8",
    )

    resources = TerminologyResourceLoader().load(
        glossary_files=[glossary_path],
        protected_term_files=[protected_path],
        abbreviation_files=[abbreviations_path],
    )

    assert any(entry.source_term == "Displayed ref text" for entry in resources.terminology_entries)
    assert any(entry.source_term == "P001" for entry in resources.protected_terms)
    assert any(entry.source_term == "AB12" and not entry.preserve_source for entry in resources.abbreviations)
    assert any(entry.source_term == "ETCS" and entry.preserve_source for entry in resources.abbreviations)


def test_context_builder_matches_terms_and_protected_strings(tmp_path: Path) -> None:
    _package, _extraction, segmentation = _build_segments_from_sample(tmp_path)
    config_path = write_pipeline_test_config(tmp_path / "config-run")
    config = load_pipeline_config(config_path)

    resources = TerminologyResourceLoader().load(
        glossary_files=config.terminology.all_glossary_files(),
        protected_pattern_files=config.protection.all_pattern_files(),
        protected_term_files=config.protection.all_protected_term_files(),
        abbreviation_files=config.terminology.all_abbreviation_files(),
    )
    built = ContextBuilderService().build(
        segments=segmentation.segments,
        resources=resources,
        source_language=config.project.source_language,
        target_language=config.project.target_language,
    )

    assert built.summary.context_count == 16
    assert built.summary.matched_terminology_count >= 2
    assert built.summary.matched_protected_count >= 5

    field_context = next(item for item in built.items if item.plain_source_text == "Displayed ref text")
    assert field_context.matched_terminology[0].target_term == "Показан референтен текст"
    assert any("placeholders" in instruction.lower() for instruction in field_context.translation_instructions)

    protected_context = next(item for item in built.items if item.plain_source_text == "ETCS")
    assert protected_context.protected_strings[0].text == "ETCS"
    assert any("may not require translation" in instruction.lower() for instruction in protected_context.translation_instructions)

    review_context = next(item for item in built.items if "AB12" in (item.plain_source_text or ""))
    assert any("manual review" in warning.lower() for warning in review_context.warnings)


def test_context_builder_uses_document_specific_abbreviation_mapping(tmp_path: Path) -> None:
    config_path = write_pipeline_test_config(tmp_path / "abbr-run")
    config = load_pipeline_config(config_path)
    resources = TerminologyResourceLoader().load(
        glossary_files=config.terminology.all_glossary_files(),
        abbreviation_files=config.terminology.all_abbreviation_files(),
    )

    segment = Segment(
        segment_id="segment-abbr",
        part_name="word/document.xml",
        block_id="block-abbr",
        sequence_index=0,
        source_text="AB12 kontrola",
        plain_source_text="AB12 kontrola",
        protected_text="AB12 kontrola",
        source_text_with_tokens="AB12 kontrola",
        metadata={"part_role": "document", "block_parent_kind": "paragraph"},
    )
    built = ContextBuilderService().build(
        segments=[segment],
        resources=resources,
        source_language="cs",
        target_language="bg",
    )

    context_item = built.items[0]
    assert any(match.source_term == "AB12" and match.target_term == "АБ12" for match in context_item.matched_terminology)
    assert any("bulgarian abbreviations" in instruction.lower() for instruction in context_item.translation_instructions)


def test_pipeline_run_to_build_context_completes(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    config_path = write_pipeline_test_config(tmp_path)
    exit_code = main(["run", "--config", str(config_path), "--to-stage", "build_context", "--run-id", "to-context"])
    captured = capsys.readouterr()

    manifest_path = tmp_path / "work" / "runs" / "to-context" / "run_manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    context_dir = (
        tmp_path
        / "work"
        / "documents"
        / manifest_data["doc_id"]
        / "05_build_context"
    )

    assert exit_code == 0
    assert manifest_data["status"] == "completed"
    assert [checkpoint["stage_name"] for checkpoint in manifest_data["checkpoints"]] == [
        "load_package",
        "discover_parts",
        "extract_content",
        "segment_protect",
        "build_context",
    ]
    assert len(read_jsonl(context_dir / "contexts.jsonl")) == 16
    assert read_json(context_dir / "summary.json")["matched_terminology_count"] >= 2
    assert read_json(context_dir / "resources.json")["abbreviations"]
