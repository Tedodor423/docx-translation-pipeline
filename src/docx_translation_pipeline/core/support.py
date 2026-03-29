from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .enums import SupportLevel


@dataclass(frozen=True, slots=True)
class SupportRule:
    code: str
    level: SupportLevel
    feature: str
    description: str


SUPPORT_MATRIX: dict[str, SupportRule] = {
    "fully_supported_plain_paragraph": SupportRule(
        code="fully_supported_plain_paragraph",
        level=SupportLevel.FULLY_SUPPORTED,
        feature="plain_paragraphs",
        description="Visible paragraph text in supported document parts.",
    ),
    "fully_supported_table": SupportRule(
        code="fully_supported_table",
        level=SupportLevel.FULLY_SUPPORTED,
        feature="tables",
        description="Visible text inside supported table-cell paragraphs.",
    ),
    "fully_supported_header_footer": SupportRule(
        code="fully_supported_header_footer",
        level=SupportLevel.FULLY_SUPPORTED,
        feature="headers_footers",
        description="Visible paragraph text in standard header and footer parts.",
    ),
    "fully_supported_footnote_endnote": SupportRule(
        code="fully_supported_footnote_endnote",
        level=SupportLevel.FULLY_SUPPORTED,
        feature="footnotes_endnotes",
        description="Visible paragraph text in standard footnote and endnote parts.",
    ),
    "partial_hyperlink": SupportRule(
        code="partial_hyperlink",
        level=SupportLevel.PARTIALLY_SUPPORTED,
        feature="hyperlinks",
        description="Hyperlink visible text and boundary machinery are handled conservatively, but hyperlink functionality is not fully validated.",
    ),
    "partial_bookmark_span": SupportRule(
        code="partial_bookmark_span",
        level=SupportLevel.PARTIALLY_SUPPORTED,
        feature="bookmarks",
        description="Bookmark boundaries are preserved structurally, but complex bookmark span behavior still needs review.",
    ),
    "partial_field_structure": SupportRule(
        code="partial_field_structure",
        level=SupportLevel.PARTIALLY_SUPPORTED,
        feature="field_like_structures",
        description="Visible field-result text and field boundaries are preserved conservatively, but field execution semantics are not fully validated.",
    ),
    "partial_textbox": SupportRule(
        code="partial_textbox",
        level=SupportLevel.PARTIALLY_SUPPORTED,
        feature="text_boxes",
        description="Word text boxes backed by w:txbxContent are extracted and reinserted conservatively, but broader shape-text behavior is still not fully validated.",
    ),
    "partial_highlight_semantics": SupportRule(
        code="partial_highlight_semantics",
        level=SupportLevel.PARTIALLY_SUPPORTED,
        feature="highlighted_text_semantics",
        description="Highlight color is surfaced, but semantic meaning of highlight color is not modeled automatically.",
    ),
    "mixed_formatting_risk": SupportRule(
        code="mixed_formatting_risk",
        level=SupportLevel.PARTIALLY_SUPPORTED,
        feature="mixed_formatting_inside_runs",
        description="Mixed formatting may require unsafe redistribution of translated text across style spans.",
    ),
    "unsupported_textbox": SupportRule(
        code="unsupported_textbox",
        level=SupportLevel.UNSUPPORTED,
        feature="text_boxes",
        description="Text boxes without standard w:txbxContent paragraph content are outside the current extraction and reinsertion support boundary.",
    ),
    "unsupported_shape_text": SupportRule(
        code="unsupported_shape_text",
        level=SupportLevel.UNSUPPORTED,
        feature="shape_text",
        description="Shape text is outside the current extraction and reinsertion support boundary.",
    ),
    "unsupported_comment": SupportRule(
        code="unsupported_comment",
        level=SupportLevel.UNSUPPORTED,
        feature="comments",
        description="Comments are discovered but not translated or reinserted.",
    ),
    "unsupported_content_control": SupportRule(
        code="unsupported_content_control",
        level=SupportLevel.UNSUPPORTED,
        feature="content_controls",
        description="Content controls are outside the current extraction and reinsertion support boundary.",
    ),
    "unsupported_image_text": SupportRule(
        code="unsupported_image_text",
        level=SupportLevel.UNSUPPORTED,
        feature="image_contained_text",
        description="Image-contained text is not handled because OCR is not implemented.",
    ),
    "unsupported_structure": SupportRule(
        code="unsupported_structure",
        level=SupportLevel.UNSUPPORTED,
        feature="other_unsupported_structures",
        description="An unsupported OOXML structure was detected and conservatively skipped.",
    ),
}


def support_level_for_reason(code: str) -> SupportLevel:
    rule = SUPPORT_MATRIX.get(code)
    if rule is None:
        return SupportLevel.PARTIALLY_SUPPORTED
    return rule.level


def combine_support_levels(reasons: Iterable[str]) -> SupportLevel:
    resolved_reasons = list(dict.fromkeys(reason for reason in reasons if reason))
    if not resolved_reasons:
        return SupportLevel.FULLY_SUPPORTED
    levels = {support_level_for_reason(reason) for reason in resolved_reasons}
    if SupportLevel.UNSUPPORTED in levels:
        return SupportLevel.UNSUPPORTED
    if SupportLevel.PARTIALLY_SUPPORTED in levels:
        return SupportLevel.PARTIALLY_SUPPORTED
    return SupportLevel.FULLY_SUPPORTED


def count_support_levels(levels: Iterable[SupportLevel]) -> dict[str, int]:
    counts: dict[str, int] = {
        SupportLevel.FULLY_SUPPORTED.value: 0,
        SupportLevel.PARTIALLY_SUPPORTED.value: 0,
        SupportLevel.UNSUPPORTED.value: 0,
    }
    for level in levels:
        counts[level.value] = counts.get(level.value, 0) + 1
    return counts


def count_support_reasons(reasons: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for reason in reasons:
        if not reason:
            continue
        counts[reason] = counts.get(reason, 0) + 1
    return dict(sorted(counts.items()))
