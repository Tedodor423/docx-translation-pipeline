from __future__ import annotations

from typing import Literal

from pydantic import Field

from docx_translation_pipeline import SCHEMA_VERSION, __version__

from ..core.enums import IssueSeverity, ProviderKind
from ..core.types import JsonDict, PipelineBaseModel


class TerminologyEntry(PipelineBaseModel):
    entry_id: str
    source_term: str
    target_term: str
    notes: str | None = None
    forbidden_alternatives: list[str] = Field(default_factory=list)
    case_sensitive: bool = False
    source_file: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class ProtectedTermEntry(PipelineBaseModel):
    entry_id: str
    source_term: str
    preserve_reason: str
    notes: str | None = None
    case_sensitive: bool = True
    match_kind: Literal["exact", "regex"] = "exact"
    pattern: str | None = None
    source_file: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class AbbreviationEntry(PipelineBaseModel):
    entry_id: str
    source_term: str
    target_term: str | None = None
    preserve_source: bool = True
    notes: str | None = None
    case_sensitive: bool = True
    source_file: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class AnnotationGlossaryEntry(PipelineBaseModel):
    entry_id: str
    abbreviation: str
    meaning: str
    source_file: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class AbbreviationHint(PipelineBaseModel):
    entry_id: str
    source_term: str
    target_term: str
    matched_text: str
    match_start: int
    match_end: int
    notes: str | None = None
    case_sensitive: bool = True
    source_file: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class MatchedTerminologyEntry(PipelineBaseModel):
    entry_id: str
    source_term: str
    target_term: str
    matched_text: str
    match_start: int
    match_end: int
    notes: str | None = None
    forbidden_alternatives: list[str] = Field(default_factory=list)
    case_sensitive: bool = False
    source_file: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class ProtectedStringMatch(PipelineBaseModel):
    entry_id: str
    text: str
    normalized_text: str
    preserve_reason: str
    match_start: int | None = None
    match_end: int | None = None
    case_sensitive: bool = True
    source_file: str | None = None
    source_kind: str
    token_ids: list[str] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)


class TerminologyResources(PipelineBaseModel):
    terminology_entries: list[TerminologyEntry] = Field(default_factory=list)
    protected_terms: list[ProtectedTermEntry] = Field(default_factory=list)
    abbreviations: list[AbbreviationEntry] = Field(default_factory=list)
    annotation_glossary: list[AnnotationGlossaryEntry] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    translation_notes: list[str] = Field(default_factory=list)


class TranslationContextPackage(PipelineBaseModel):
    segment_id: str
    part_name: str
    block_id: str | None = None
    source_text_with_tokens: str
    plain_source_text: str | None = None
    previous_segment_text: str | None = None
    next_segment_text: str | None = None
    chapter_section_hint: str | None = None
    matched_terminology: list[MatchedTerminologyEntry] = Field(default_factory=list)
    abbreviation_hints: list[AbbreviationHint] = Field(default_factory=list)
    protected_strings: list[ProtectedStringMatch] = Field(default_factory=list)
    translation_instructions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)


class ContextBuildSummary(PipelineBaseModel):
    segment_count: int = 0
    context_count: int = 0
    loaded_terminology_count: int = 0
    loaded_protected_term_count: int = 0
    loaded_abbreviation_count: int = 0
    matched_terminology_count: int = 0
    matched_protected_count: int = 0
    risky_segment_count: int = 0
    notes: list[str] = Field(default_factory=list)


class TranslationContextBundle(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    source_language: str
    target_language: str
    items: list[TranslationContextPackage] = Field(default_factory=list)
    summary: ContextBuildSummary
    resources: TerminologyResources = Field(default_factory=TerminologyResources)
    metadata: JsonDict = Field(default_factory=dict)


class TranslationIssue(PipelineBaseModel):
    code: str
    message: str
    severity: IssueSeverity = IssueSeverity.WARNING
    metadata: JsonDict = Field(default_factory=dict)


class TranslationRequestItem(PipelineBaseModel):
    segment_id: str
    part_name: str
    source_text_with_tokens: str
    plain_source_text: str | None = None
    previous_segment_text: str | None = None
    next_segment_text: str | None = None
    chapter_section_hint: str | None = None
    matched_terminology: list[MatchedTerminologyEntry] = Field(default_factory=list)
    abbreviation_hints: list[AbbreviationHint] = Field(default_factory=list)
    protected_strings: list[ProtectedStringMatch] = Field(default_factory=list)
    translation_instructions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    expected_tokens: list[str] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)


class TranslationRequest(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    request_id: str
    provider_kind: ProviderKind
    source_language: str
    target_language: str
    batch_size: int
    dry_run: bool = False
    items: list[TranslationRequestItem] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)


class TranslationPromptBatch(PipelineBaseModel):
    batch_id: str
    request_id: str
    provider_kind: ProviderKind
    model_name: str | None = None
    source_language: str
    target_language: str
    segment_ids: list[str] = Field(default_factory=list)
    system_prompt: str
    user_prompt: str
    request_payload: JsonDict = Field(default_factory=dict)
    response_schema: JsonDict = Field(default_factory=dict)
    metadata: JsonDict = Field(default_factory=dict)


class TranslationAttempt(PipelineBaseModel):
    batch_id: str
    attempt_index: int
    provider_kind: ProviderKind
    transport: str
    segment_ids: list[str] = Field(default_factory=list)
    success: bool = False
    error_code: str | None = None
    error_message: str | None = None
    raw_response_text: str | None = None
    issues: list[TranslationIssue] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)


class TranslationResultItem(PipelineBaseModel):
    segment_id: str
    translation: str
    preserved_tokens: list[str] = Field(default_factory=list)
    applied_terminology_entry_ids: list[str] = Field(default_factory=list)
    issues: list[TranslationIssue] = Field(default_factory=list)
    needs_review: bool = False
    provider_metadata: JsonDict = Field(default_factory=dict)


class TranslationSummary(PipelineBaseModel):
    batch_count: int = 0
    segment_count: int = 0
    translated_count: int = 0
    needs_review_count: int = 0
    validation_failure_count: int = 0
    retry_count: int = 0
    dry_run: bool = False
    issue_counts_by_code: dict[str, int] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class TranslationResult(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    producer_version: str = __version__
    request_id: str
    provider_kind: ProviderKind
    items: list[TranslationResultItem] = Field(default_factory=list)
    raw_response_path: str | None = None
    dry_run: bool = False
    summary: TranslationSummary | None = None
    metadata: JsonDict = Field(default_factory=dict)


class TranslationProviderOutput(PipelineBaseModel):
    request: TranslationRequest
    prompts: list[TranslationPromptBatch] = Field(default_factory=list)
    attempts: list[TranslationAttempt] = Field(default_factory=list)
    result: TranslationResult
