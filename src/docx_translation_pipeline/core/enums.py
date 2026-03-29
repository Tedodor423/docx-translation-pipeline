from __future__ import annotations

from enum import StrEnum


class ArtifactLayout(StrEnum):
    HYBRID = "hybrid"
    PER_RUN_ONLY = "per_run_only"
    PER_DOCUMENT_ONLY = "per_document_only"


class ProviderKind(StrEnum):
    STUB = "stub"
    LLM_JSON = "llm_json"


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class StageName(StrEnum):
    LOAD_PACKAGE = "load_package"
    DISCOVER_PARTS = "discover_parts"
    EXTRACT_CONTENT = "extract_content"
    SEGMENT_PROTECT = "segment_protect"
    BUILD_CONTEXT = "build_context"
    TRANSLATE = "translate"
    REINSERT = "reinsert"
    VALIDATE = "validate"
    EXPORT = "export"


class PartRole(StrEnum):
    DOCUMENT = "document"
    HEADER = "header"
    FOOTER = "footer"
    FOOTNOTE = "footnote"
    ENDNOTE = "endnote"
    COMMENT = "comment"
    STYLE = "style"
    NUMBERING = "numbering"
    SETTINGS = "settings"
    WEB_SETTINGS = "web_settings"
    FONT_TABLE = "font_table"
    THEME = "theme"
    RELATIONSHIPS = "relationships"
    CUSTOM_XML = "custom_xml"
    PROPERTIES = "properties"
    MEDIA = "media"
    EMBEDDING = "embedding"
    OTHER = "other"


class ContainerKind(StrEnum):
    PARAGRAPH = "paragraph"
    TABLE_CELL = "table_cell"
    TEXT_BOX = "text_box"
    SHAPE_TEXT = "shape_text"
    HYPERLINK = "hyperlink"
    FIELD_RESULT = "field_result"
    FOOTNOTE = "footnote"
    ENDNOTE = "endnote"
    COMMENT = "comment"
    HEADER = "header"
    FOOTER = "footer"
    OTHER = "other"


class TokenKind(StrEnum):
    PROTECTED_IDENTIFIER = "protected_identifier"
    ABBREVIATION = "abbreviation"
    HYPERLINK_TARGET = "hyperlink_target"
    HYPERLINK_START = "hyperlink_start"
    HYPERLINK_END = "hyperlink_end"
    BOOKMARK_START = "bookmark_start"
    BOOKMARK_END = "bookmark_end"
    FIELD_BEGIN = "field_begin"
    FIELD_SEPARATOR = "field_separator"
    FIELD_END = "field_end"
    LINE_BREAK = "line_break"
    TAB = "tab"
    FIELD_CODE = "field_code"
    PLACEHOLDER = "placeholder"
    OTHER = "other"


class ExtractionDisposition(StrEnum):
    TRANSLATABLE = "translatable"
    PROTECTED = "protected"
    AMBIGUOUS = "ambiguous"


class SupportLevel(StrEnum):
    FULLY_SUPPORTED = "fully_supported"
    PARTIALLY_SUPPORTED = "partially_supported"
    UNSUPPORTED = "unsupported"


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    FAILED = "failed"
    COMPLETED = "completed"


class CheckpointStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    FAILED = "failed"
    COMPLETED = "completed"
    SKIPPED = "skipped"


class IssueSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class ReinsertionStatus(StrEnum):
    REINSERTED = "reinserted"
    SKIPPED = "skipped"
    REVIEW = "review"


class SegmentOutcomeStatus(StrEnum):
    CLEAN_REINSERTED = "clean_reinserted"
    RECOVERED_AFTER_RETRY = "recovered_after_retry"
    REVIEW_REQUIRED = "review_required"
    HARD_BLOCKED_STRUCTURAL = "hard_blocked_structural"
    HARD_BLOCKED_TOKEN_INTEGRITY = "hard_blocked_token_integrity"
    NON_TRANSLATABLE = "non_translatable"
    UNSUPPORTED = "unsupported"


class RecommendedAction(StrEnum):
    RETRY_AUTOMATIC = "retry_automatic"
    MANUAL_WORD_REVIEW = "manual_word_review"
    MANUAL_XML_REVIEW = "manual_xml_review"
    LEAVE_UNCHANGED = "leave_unchanged"


def all_stage_names() -> list[StageName]:
    return [
        StageName.LOAD_PACKAGE,
        StageName.DISCOVER_PARTS,
        StageName.EXTRACT_CONTENT,
        StageName.SEGMENT_PROTECT,
        StageName.BUILD_CONTEXT,
        StageName.TRANSLATE,
        StageName.REINSERT,
        StageName.VALIDATE,
        StageName.EXPORT,
    ]


def default_enabled_stage_names() -> list[StageName]:
    return [
        StageName.LOAD_PACKAGE,
        StageName.DISCOVER_PARTS,
        StageName.EXTRACT_CONTENT,
        StageName.SEGMENT_PROTECT,
        StageName.BUILD_CONTEXT,
        StageName.TRANSLATE,
        StageName.REINSERT,
        StageName.VALIDATE,
        StageName.EXPORT,
    ]
