from __future__ import annotations

from pydantic import Field, field_validator

from ..core.enums import ContainerKind, ExtractionDisposition, PartRole, SupportLevel, TokenKind
from ..core.types import JsonDict, PipelineBaseModel


class StyleRefs(PipelineBaseModel):
    paragraph_style_id: str | None = None
    run_style_id: str | None = None
    character_style_id: str | None = None
    table_style_id: str | None = None
    numbering_id: str | None = None
    language: str | None = None


class BookmarkRef(PipelineBaseModel):
    bookmark_id: str | None = None
    name: str | None = None


class HyperlinkRef(PipelineBaseModel):
    relationship_id: str | None = None
    anchor: str | None = None
    target: str | None = None
    is_external: bool | None = None


class FieldRef(PipelineBaseModel):
    instruction: str | None = None
    field_type: str | None = None
    is_locked: bool | None = None


class PackagePart(PipelineBaseModel):
    part_name: str
    normalized_part_name: str | None = None
    entry_index: int | None = None
    extension: str | None = None
    content_type: str | None = None
    relationship_type: str | None = None
    relationship_types: list[str] = Field(default_factory=list)
    relationship_source_parts: list[str] = Field(default_factory=list)
    root_tag: str | None = None
    root_namespace: str | None = None
    root_local_name: str | None = None
    is_xml: bool = True
    role: PartRole = PartRole.OTHER
    size_bytes: int | None = None
    compressed_size_bytes: int | None = None
    crc32: int | None = None
    sha256: str | None = None
    is_relevant_text_part: bool = False
    discovery_reason: str | None = None


class TextAnchor(PipelineBaseModel):
    part_name: str
    container_kind: ContainerKind
    xml_path: str
    container_path: list[str] = Field(default_factory=list)
    run_xml_path: str | None = None
    character_start: int = 0
    character_end: int = 0
    paragraph_index: int | None = None
    table_position: list[int] = Field(default_factory=list)
    bookmark: BookmarkRef | None = None
    hyperlink: HyperlinkRef | None = None
    field: FieldRef | None = None
    metadata: JsonDict = Field(default_factory=dict)

    @field_validator("character_start", "character_end")
    @classmethod
    def validate_offsets(cls, value: int) -> int:
        if value < 0:
            raise ValueError("Character offsets must be non-negative.")
        return value


class TextUnit(PipelineBaseModel):
    unit_id: str
    anchor: TextAnchor
    source_text: str
    normalized_text: str
    style_refs: StyleRefs | None = None
    highlight: str | None = None
    is_translatable: bool = True
    part_role: PartRole = PartRole.OTHER
    metadata: JsonDict = Field(default_factory=dict)


class CandidateNodeMetadata(PipelineBaseModel):
    paragraph_xml_path: str | None = None
    text_box_xml_path: str | None = None
    table_xml_path: str | None = None
    table_row_xml_path: str | None = None
    table_cell_xml_path: str | None = None
    run_index_in_paragraph: int | None = None
    text_index_in_run: int | None = None
    xml_space_preserve: bool = False
    highlight_color: str | None = None
    in_table: bool = False
    in_text_box: bool = False
    in_hyperlink: bool = False
    ancestor_tags: list[str] = Field(default_factory=list)


class CandidateTextNode(PipelineBaseModel):
    item_id: str
    part_name: str
    part_role: PartRole = PartRole.OTHER
    anchor: TextAnchor
    raw_text: str
    normalized_text: str
    parent_block_type: ContainerKind = ContainerKind.OTHER
    classification: ExtractionDisposition = ExtractionDisposition.TRANSLATABLE
    is_translatable_candidate: bool = True
    classification_reason: str
    support_level: SupportLevel = SupportLevel.FULLY_SUPPORTED
    support_reasons: list[str] = Field(default_factory=list)
    metadata: CandidateNodeMetadata


class ExtractionSummary(PipelineBaseModel):
    supported_part_count: int = 0
    extracted_part_count: int = 0
    item_count: int = 0
    translatable_count: int = 0
    protected_count: int = 0
    ambiguous_count: int = 0
    skipped_whitespace_count: int = 0
    skipped_non_visible_count: int = 0
    skipped_unsupported_context_count: int = 0
    support_counts_by_level: dict[str, int] = Field(default_factory=dict)
    support_reason_counts: dict[str, int] = Field(default_factory=dict)
    skipped_support_reason_counts: dict[str, int] = Field(default_factory=dict)
    skipped_part_names: list[str] = Field(default_factory=list)
    skipped_notes: list[str] = Field(default_factory=list)


class Token(PipelineBaseModel):
    token_id: str
    kind: TokenKind
    source_text: str
    placeholder: str
    span_start: int
    span_end: int
    preserve_reason: str
    part_name: str | None = None
    block_id: str | None = None
    source_item_ids: list[str] = Field(default_factory=list)
    anchor_xml_paths: list[str] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)

    @field_validator("span_start", "span_end")
    @classmethod
    def validate_span(cls, value: int) -> int:
        if value < 0:
            raise ValueError("Token spans must be non-negative.")
        return value


class Segment(PipelineBaseModel):
    segment_id: str
    source_unit_ids: list[str] = Field(default_factory=list)
    source_item_ids: list[str] = Field(default_factory=list)
    part_name: str
    block_id: str | None = None
    block_xml_path: str | None = None
    sequence_index: int
    source_text: str
    plain_source_text: str | None = None
    protected_text: str
    source_text_with_tokens: str | None = None
    token_ids: list[str] = Field(default_factory=list)
    tokens: list[Token] = Field(default_factory=list)
    previous_segment_id: str | None = None
    next_segment_id: str | None = None
    previous_block_id: str | None = None
    next_block_id: str | None = None
    is_translatable: bool = True
    requires_review: bool = False
    support_level: SupportLevel = SupportLevel.FULLY_SUPPORTED
    support_reasons: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metadata: JsonDict = Field(default_factory=dict)


class SegmentContext(PipelineBaseModel):
    segment_id: str
    part_name: str
    heading_path: list[str] = Field(default_factory=list)
    previous_segment_ids: list[str] = Field(default_factory=list)
    next_segment_ids: list[str] = Field(default_factory=list)
    container_summary: str | None = None
    metadata: JsonDict = Field(default_factory=dict)


class SegmentationSummary(PipelineBaseModel):
    extracted_node_count: int = 0
    logical_segment_count: int = 0
    token_count: int = 0
    token_counts_by_type: dict[str, int] = Field(default_factory=dict)
    review_segment_count: int = 0
    review_segment_ids: list[str] = Field(default_factory=list)
    non_translatable_segment_count: int = 0
    support_counts_by_level: dict[str, int] = Field(default_factory=dict)
    support_reason_counts: dict[str, int] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
