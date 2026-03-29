from __future__ import annotations

from pathlib import Path

from docx_translation_pipeline.core.enums import (
    ContainerKind,
    ExtractionDisposition,
    IssueSeverity,
    PartRole,
    ProviderKind,
    StageName,
    TokenKind,
)
from docx_translation_pipeline.models import (
    AbbreviationEntry,
    CandidateNodeMetadata,
    CandidateTextNode,
    ContextBuildSummary,
    ExtractionSummary,
    MatchedTerminologyEntry,
    PackagePart,
    ProtectedStringMatch,
    ProtectedTermEntry,
    QAIssue,
    RunManifest,
    Segment,
    SegmentationSummary,
    TerminologyEntry,
    TerminologyResources,
    TextAnchor,
    Token,
    TranslationContextBundle,
    TranslationContextPackage,
    TranslationIssue,
    TranslationPromptBatch,
    TranslationRequest,
    TranslationRequestItem,
    TranslationResult,
    TranslationResultItem,
    TranslationSummary,
)


def test_package_part_roundtrip() -> None:
    part = PackagePart(
        part_name="word/document.xml",
        content_type="application/xml",
        role=PartRole.DOCUMENT,
        size_bytes=123,
        sha256="abc123",
    )

    restored = PackagePart.model_validate(part.model_dump(mode="json"))
    assert restored.part_name == "word/document.xml"
    assert restored.role == PartRole.DOCUMENT


def test_text_anchor_segment_translation_and_qa_roundtrip() -> None:
    anchor = TextAnchor(
        part_name="word/document.xml",
        container_kind=ContainerKind.TEXT_BOX,
        xml_path="/w:document/w:body/w:p[1]/w:r[1]/w:t[1]",
        container_path=["body", "textbox"],
        character_start=0,
        character_end=10,
    )
    segment = Segment(
        segment_id="segment-1",
        source_unit_ids=["unit-1"],
        source_item_ids=["unit-1"],
        part_name="word/document.xml",
        block_id="block-1",
        block_xml_path="/w:document/w:body/w:p[1]",
        sequence_index=0,
        source_text="Ahoj",
        plain_source_text="Ahoj",
        protected_text="Ahoj",
        source_text_with_tokens="Ahoj",
        token_ids=["token-1"],
    )
    request = TranslationRequest(
        request_id="request-1",
        provider_kind=ProviderKind.LLM_JSON,
        source_language="cs",
        target_language="bg",
        batch_size=2,
        items=[
            TranslationRequestItem(
                segment_id=segment.segment_id,
                part_name=segment.part_name,
                source_text_with_tokens=segment.source_text_with_tokens,
                plain_source_text=segment.plain_source_text,
                expected_tokens=segment.token_ids,
            )
        ],
    )
    issue = QAIssue(
        issue_id="issue-1",
        severity=IssueSeverity.ERROR,
        code="anchor.missing",
        message="Anchor could not be resolved.",
        stage_name=StageName.VALIDATE,
        anchor=anchor,
        segment_id=segment.segment_id,
    )

    assert TextAnchor.model_validate(anchor.model_dump(mode="json")).container_kind == ContainerKind.TEXT_BOX
    assert Segment.model_validate(segment.model_dump(mode="json")).segment_id == "segment-1"
    assert TranslationRequest.model_validate(request.model_dump(mode="json")).provider_kind == ProviderKind.LLM_JSON
    assert QAIssue.model_validate(issue.model_dump(mode="json")).severity == IssueSeverity.ERROR


def test_token_and_segmentation_summary_roundtrip() -> None:
    token = Token(
        token_id="token-1",
        kind=TokenKind.HYPERLINK_START,
        source_text="",
        placeholder="{{HYPERLINK_START_0001}}",
        span_start=0,
        span_end=24,
        preserve_reason="hyperlink_start_boundary",
        part_name="word/document.xml",
        block_id="block-1",
        source_item_ids=["item-1"],
        anchor_xml_paths=["/w:document[1]/w:body[1]/w:p[1]/w:hyperlink[1]"],
    )
    summary = SegmentationSummary(
        extracted_node_count=3,
        logical_segment_count=1,
        token_count=2,
        token_counts_by_type={"hyperlink_start": 1, "hyperlink_end": 1},
        review_segment_count=0,
    )

    restored_token = Token.model_validate(token.model_dump(mode="json"))
    restored_summary = SegmentationSummary.model_validate(summary.model_dump(mode="json"))

    assert restored_token.kind == TokenKind.HYPERLINK_START
    assert restored_summary.token_counts_by_type["hyperlink_start"] == 1


def test_translation_context_models_roundtrip() -> None:
    glossary_entry = TerminologyEntry(
        entry_id="term-1",
        source_term="Displayed ref text",
        target_term="Показан референтен текст",
        notes="Glossary test.",
    )
    protected_entry = ProtectedTermEntry(
        entry_id="protected-1",
        source_term="ETCS",
        preserve_reason="Immutable abbreviation remains unchanged.",
    )
    abbreviation_entry = AbbreviationEntry(
        entry_id="abbr-1",
        source_term="AB12",
        target_term="АБ12",
        preserve_source=False,
    )
    matched = MatchedTerminologyEntry(
        entry_id="match-1",
        source_term="Displayed ref text",
        target_term="Показан референтен текст",
        matched_text="Displayed ref text",
        match_start=0,
        match_end=18,
    )
    protected_match = ProtectedStringMatch(
        entry_id="pm-1",
        text="ETCS",
        normalized_text="ETCS",
        preserve_reason="Immutable abbreviation remains unchanged.",
        source_kind="segment_token",
    )
    context_item = TranslationContextPackage(
        segment_id="segment-1",
        part_name="word/document.xml",
        source_text_with_tokens="{{ABBR_0001}} zařízení",
        plain_source_text="ETCS zařízení",
        matched_terminology=[matched],
        protected_strings=[protected_match],
        translation_instructions=["Preserve placeholders exactly."],
    )
    bundle = TranslationContextBundle(
        source_language="cs",
        target_language="bg",
        items=[context_item],
        summary=ContextBuildSummary(segment_count=1, context_count=1),
        resources=TerminologyResources(
            terminology_entries=[glossary_entry],
            protected_terms=[protected_entry],
            abbreviations=[abbreviation_entry],
        ),
    )

    restored_bundle = TranslationContextBundle.model_validate(bundle.model_dump(mode="json"))
    assert restored_bundle.items[0].matched_terminology[0].target_term == "Показан референтен текст"
    assert restored_bundle.resources.abbreviations[0].target_term == "АБ12"


def test_translation_prompt_and_result_roundtrip() -> None:
    prompt = TranslationPromptBatch(
        batch_id="batch-1",
        request_id="request-1",
        provider_kind=ProviderKind.LLM_JSON,
        source_language="cs",
        target_language="bg",
        segment_ids=["segment-1"],
        system_prompt="Return only JSON.",
        user_prompt="Translate this batch.",
        request_payload={"segments": [{"segment_id": "segment-1"}]},
        response_schema={"required": ["items"]},
    )
    result = TranslationResult(
        request_id="request-1",
        provider_kind=ProviderKind.LLM_JSON,
        dry_run=False,
        items=[
            TranslationResultItem(
                segment_id="segment-1",
                translation="Показан референтен текст",
                preserved_tokens=[],
                issues=[
                    TranslationIssue(
                        code="terminology.reported_entry_not_found",
                        message="Test warning.",
                        severity=IssueSeverity.WARNING,
                    )
                ],
                needs_review=True,
                provider_metadata={"attempt_index": 1},
            )
        ],
        summary=TranslationSummary(
            batch_count=1,
            segment_count=1,
            translated_count=1,
            needs_review_count=1,
            validation_failure_count=0,
            retry_count=0,
            dry_run=False,
            issue_counts_by_code={"terminology.reported_entry_not_found": 1},
        ),
    )

    restored_prompt = TranslationPromptBatch.model_validate(prompt.model_dump(mode="json"))
    restored_result = TranslationResult.model_validate(result.model_dump(mode="json"))

    assert restored_prompt.segment_ids == ["segment-1"]
    assert restored_result.items[0].translation == "Показан референтен текст"
    assert restored_result.summary is not None
    assert restored_result.summary.issue_counts_by_code["terminology.reported_entry_not_found"] == 1


def test_candidate_text_node_roundtrip() -> None:
    anchor = TextAnchor(
        part_name="word/document.xml",
        container_kind=ContainerKind.PARAGRAPH,
        xml_path="/w:document[1]/w:body[1]/w:p[1]/w:r[1]/w:t[1]",
        container_path=["/w:document[1]/w:body[1]/w:p[1]"],
        run_xml_path="/w:document[1]/w:body[1]/w:p[1]/w:r[1]",
        character_start=0,
        character_end=4,
        paragraph_index=0,
    )
    node = CandidateTextNode(
        item_id="node-1",
        part_name="word/document.xml",
        part_role=PartRole.DOCUMENT,
        anchor=anchor,
        raw_text="ETCS",
        normalized_text="ETCS",
        parent_block_type=ContainerKind.PARAGRAPH,
        classification=ExtractionDisposition.PROTECTED,
        is_translatable_candidate=False,
        classification_reason="known_abbreviation",
        metadata=CandidateNodeMetadata(
            paragraph_xml_path="/w:document[1]/w:body[1]/w:p[1]",
            run_index_in_paragraph=0,
            text_index_in_run=0,
            ancestor_tags=["document", "body", "p", "r", "t"],
        ),
    )
    summary = ExtractionSummary(
        supported_part_count=5,
        extracted_part_count=5,
        item_count=1,
        translatable_count=0,
        protected_count=1,
        ambiguous_count=0,
    )

    restored_node = CandidateTextNode.model_validate(node.model_dump(mode="json"))
    restored_summary = ExtractionSummary.model_validate(summary.model_dump(mode="json"))

    assert restored_node.classification == ExtractionDisposition.PROTECTED
    assert restored_node.metadata.run_index_in_paragraph == 0
    assert restored_summary.protected_count == 1


def test_run_manifest_roundtrip() -> None:
    manifest = RunManifest(
        run_id="run-1",
        config_path=Path("config/pipeline.toml"),
        working_dir=Path("work"),
        output_dir=Path("output"),
        run_dir=Path("work/runs/run-1"),
        selected_stages=[StageName.LOAD_PACKAGE, StageName.EXPORT],
    )

    restored = RunManifest.model_validate(manifest.model_dump(mode="json"))
    assert restored.run_id == "run-1"
    assert restored.selected_stages == [StageName.LOAD_PACKAGE, StageName.EXPORT]
