from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from ..core.enums import TokenKind
from ..core.namespaces import OOXML_NAMESPACES
from ..models import CandidateTextNode, PackagePart, Token
from ..ooxml import WORDPROCESSINGML_NAMESPACE, stable_element_path
from ..ooxml.xml import require_lxml
from ..storage import stable_identifier

LOGGER = logging.getLogger(__name__)

TOKEN_PREFIXES: dict[TokenKind, str] = {
    TokenKind.PROTECTED_IDENTIFIER: "ID",
    TokenKind.ABBREVIATION: "ABBR",
    TokenKind.HYPERLINK_START: "HYPERLINK_START",
    TokenKind.HYPERLINK_END: "HYPERLINK_END",
    TokenKind.BOOKMARK_START: "BOOKMARK_START",
    TokenKind.BOOKMARK_END: "BOOKMARK_END",
    TokenKind.FIELD_BEGIN: "FIELD_BEGIN",
    TokenKind.FIELD_SEPARATOR: "FIELD_SEPARATOR",
    TokenKind.FIELD_END: "FIELD_END",
    TokenKind.LINE_BREAK: "BR",
    TokenKind.TAB: "TAB",
    TokenKind.FIELD_CODE: "FIELD",
    TokenKind.PLACEHOLDER: "TOKEN",
    TokenKind.HYPERLINK_TARGET: "HYPERLINK",
    TokenKind.OTHER: "TOKEN",
}


@dataclass(slots=True)
class ProtectedBlockResult:
    block_id: str
    block_xml_path: str
    part_name: str
    source_item_ids: list[str] = field(default_factory=list)
    plain_text: str = ""
    protected_text: str = ""
    tokens: list[Token] = field(default_factory=list)
    is_translatable: bool = True
    requires_review: bool = False
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, object] = field(default_factory=dict)


class TokenProtectionService:
    """Protect inline OOXML structure and protected node text with deterministic placeholders."""

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._logger = logger or LOGGER

    def protect_block(
        self,
        *,
        doc_id: str,
        part: PackagePart,
        paragraph: Any | None,
        block_id: str,
        block_xml_path: str,
        source_items: list[CandidateTextNode],
    ) -> ProtectedBlockResult:
        if paragraph is None:
            result = self._fallback_result(
                doc_id=doc_id,
                part=part,
                block_id=block_id,
                block_xml_path=block_xml_path,
                source_items=source_items,
            )
            result.warnings.append("Paragraph block could not be resolved from the original OOXML tree.")
            result.requires_review = True
            return result

        etree_module = require_lxml()
        item_by_path = {item.anchor.xml_path: item for item in source_items}

        plain_parts: list[str] = []
        protected_parts: list[str] = []
        tokens: list[Token] = []
        notes: list[str] = []
        warnings: list[str] = []
        source_item_ids: list[str] = []
        token_sequence = 0
        current_length = 0

        def append_plain(text: str) -> None:
            if text:
                plain_parts.append(text)

        def append_protected(text: str) -> None:
            nonlocal current_length
            if text:
                protected_parts.append(text)
                current_length += len(text)

        def build_token(
            *,
            kind: TokenKind,
            source_text: str,
            preserve_reason: str,
            anchor_xml_paths: list[str],
            source_item_ids_for_token: list[str],
            metadata: dict[str, object],
        ) -> Token:
            nonlocal token_sequence, current_length
            token_sequence += 1
            prefix = TOKEN_PREFIXES.get(kind, "TOKEN")
            placeholder = f"{{{{{prefix}_{token_sequence:04d}}}}}"
            span_start = current_length
            append_protected(placeholder)
            span_end = current_length
            token_id = stable_identifier(
                doc_id,
                part.part_name,
                block_id,
                kind.value,
                "|".join(anchor_xml_paths),
                str(token_sequence),
            )
            return Token(
                token_id=token_id,
                kind=kind,
                source_text=source_text,
                placeholder=placeholder,
                span_start=span_start,
                span_end=span_end,
                preserve_reason=preserve_reason,
                part_name=part.part_name,
                block_id=block_id,
                source_item_ids=source_item_ids_for_token,
                anchor_xml_paths=anchor_xml_paths,
                metadata=metadata,
            )

        for event, element in etree_module.iterwalk(paragraph, events=("start", "end")):
            tag = getattr(element, "tag", None)
            if not isinstance(tag, str) or not tag.startswith("{"):
                continue

            local_name = tag.rsplit("}", 1)[1]

            if event == "start" and tag == f"{{{WORDPROCESSINGML_NAMESPACE}}}t":
                text_path = stable_element_path(element)
                item = item_by_path.get(text_path)
                if item is None:
                    continue

                source_item_ids.append(item.item_id)
                append_plain(item.raw_text)

                if item.classification.value == "protected":
                    kind = TokenKind.ABBREVIATION if item.classification_reason == "known_abbreviation" else TokenKind.PROTECTED_IDENTIFIER
                    token = build_token(
                        kind=kind,
                        source_text=item.raw_text,
                        preserve_reason=item.classification_reason,
                        anchor_xml_paths=[item.anchor.xml_path],
                        source_item_ids_for_token=[item.item_id],
                        metadata={
                            "classification": item.classification.value,
                            "classification_reason": item.classification_reason,
                        },
                    )
                    tokens.append(token)
                    continue

                if item.classification.value == "ambiguous":
                    warnings.append(
                        f"Ambiguous source item '{item.raw_text}' retained without protection in block {block_xml_path}."
                    )
                    append_protected(item.raw_text)
                    continue

                append_protected(item.raw_text)
                continue

            if event == "start" and tag == f"{{{WORDPROCESSINGML_NAMESPACE}}}br":
                token = build_token(
                    kind=TokenKind.LINE_BREAK,
                    source_text="\n",
                    preserve_reason="line_break",
                    anchor_xml_paths=[stable_element_path(element)],
                    source_item_ids_for_token=[],
                    metadata={"xml_path": stable_element_path(element)},
                )
                tokens.append(token)
                append_plain("\n")
                continue

            if event == "start" and tag == f"{{{WORDPROCESSINGML_NAMESPACE}}}tab":
                token = build_token(
                    kind=TokenKind.TAB,
                    source_text="\t",
                    preserve_reason="tab_character",
                    anchor_xml_paths=[stable_element_path(element)],
                    source_item_ids_for_token=[],
                    metadata={"xml_path": stable_element_path(element)},
                )
                tokens.append(token)
                append_plain("\t")
                continue

            if event == "start" and tag == f"{{{WORDPROCESSINGML_NAMESPACE}}}bookmarkStart":
                bookmark_id = element.get(f"{{{WORDPROCESSINGML_NAMESPACE}}}id")
                bookmark_name = element.get(f"{{{WORDPROCESSINGML_NAMESPACE}}}name")
                token = build_token(
                    kind=TokenKind.BOOKMARK_START,
                    source_text="",
                    preserve_reason="bookmark_start_boundary",
                    anchor_xml_paths=[stable_element_path(element)],
                    source_item_ids_for_token=[],
                    metadata={
                        "bookmark_id": bookmark_id,
                        "bookmark_name": bookmark_name,
                        "placement": "start",
                    },
                )
                tokens.append(token)
                notes.append("Bookmark boundary tokenized for later reinsertion.")
                continue

            if event == "start" and tag == f"{{{WORDPROCESSINGML_NAMESPACE}}}bookmarkEnd":
                bookmark_id = element.get(f"{{{WORDPROCESSINGML_NAMESPACE}}}id")
                token = build_token(
                    kind=TokenKind.BOOKMARK_END,
                    source_text="",
                    preserve_reason="bookmark_end_boundary",
                    anchor_xml_paths=[stable_element_path(element)],
                    source_item_ids_for_token=[],
                    metadata={
                        "bookmark_id": bookmark_id,
                        "placement": "end",
                    },
                )
                tokens.append(token)
                notes.append("Bookmark boundary tokenized for later reinsertion.")
                continue

            if tag == f"{{{WORDPROCESSINGML_NAMESPACE}}}hyperlink":
                if not self._has_visible_text(element, item_by_path):
                    continue
                if event == "start":
                    token = build_token(
                        kind=TokenKind.HYPERLINK_START,
                        source_text="",
                        preserve_reason="hyperlink_start_boundary",
                        anchor_xml_paths=[stable_element_path(element)],
                        source_item_ids_for_token=self._descendant_item_ids(element, item_by_path),
                        metadata={
                            "placement": "start",
                            "relationship_id": element.get(f"{{{OOXML_NAMESPACES['r']}}}id"),
                            "anchor": element.get(f"{{{WORDPROCESSINGML_NAMESPACE}}}anchor"),
                        },
                    )
                    tokens.append(token)
                    notes.append("Hyperlink boundary tokenized for later reinsertion.")
                else:
                    token = build_token(
                        kind=TokenKind.HYPERLINK_END,
                        source_text="",
                        preserve_reason="hyperlink_end_boundary",
                        anchor_xml_paths=[stable_element_path(element)],
                        source_item_ids_for_token=self._descendant_item_ids(element, item_by_path),
                        metadata={
                            "placement": "end",
                            "relationship_id": element.get(f"{{{OOXML_NAMESPACES['r']}}}id"),
                            "anchor": element.get(f"{{{WORDPROCESSINGML_NAMESPACE}}}anchor"),
                        },
                    )
                    tokens.append(token)
                    notes.append("Hyperlink boundary tokenized for later reinsertion.")
                continue

            if event == "start" and tag == f"{{{WORDPROCESSINGML_NAMESPACE}}}fldChar":
                fld_type = (element.get(f"{{{WORDPROCESSINGML_NAMESPACE}}}fldCharType") or "").lower()
                kind = {
                    "begin": TokenKind.FIELD_BEGIN,
                    "separate": TokenKind.FIELD_SEPARATOR,
                    "end": TokenKind.FIELD_END,
                }.get(fld_type)
                if kind is None:
                    continue
                token = build_token(
                    kind=kind,
                    source_text="",
                    preserve_reason=f"field_{fld_type}_boundary",
                    anchor_xml_paths=[stable_element_path(element)],
                    source_item_ids_for_token=[],
                    metadata={
                        "field_char_type": fld_type,
                    },
                )
                tokens.append(token)
                notes.append("Field boundary tokenized for later reinsertion.")
                continue

        plain_text = "".join(plain_parts)
        protected_text = "".join(protected_parts)

        deduped_notes = list(dict.fromkeys(notes))
        deduped_warnings = list(dict.fromkeys(warnings))
        is_translatable = any(item.is_translatable_candidate for item in source_items)
        requires_review = any(item.classification.value == "ambiguous" for item in source_items) or bool(deduped_warnings)

        if not is_translatable:
            deduped_notes.append("Block contains no translatable candidate text after protection.")

        return ProtectedBlockResult(
            block_id=block_id,
            block_xml_path=block_xml_path,
            part_name=part.part_name,
            source_item_ids=list(dict.fromkeys(source_item_ids)),
            plain_text=plain_text,
            protected_text=protected_text,
            tokens=tokens,
            is_translatable=is_translatable,
            requires_review=requires_review,
            notes=deduped_notes,
            warnings=deduped_warnings,
            metadata={
                "tokenized_hyperlinks": len([token for token in tokens if token.kind in {TokenKind.HYPERLINK_START, TokenKind.HYPERLINK_END}]),
                "tokenized_bookmarks": len([token for token in tokens if token.kind in {TokenKind.BOOKMARK_START, TokenKind.BOOKMARK_END}]),
                "tokenized_fields": len([token for token in tokens if token.kind in {TokenKind.FIELD_BEGIN, TokenKind.FIELD_SEPARATOR, TokenKind.FIELD_END}]),
            },
        )

    def _fallback_result(
        self,
        *,
        doc_id: str,
        part: PackagePart,
        block_id: str,
        block_xml_path: str,
        source_items: list[CandidateTextNode],
    ) -> ProtectedBlockResult:
        plain_text = "".join(item.raw_text for item in source_items)
        protected_text = plain_text
        requires_review = any(item.classification.value == "ambiguous" for item in source_items)
        return ProtectedBlockResult(
            block_id=block_id,
            block_xml_path=block_xml_path,
            part_name=part.part_name,
            source_item_ids=[item.item_id for item in source_items],
            plain_text=plain_text,
            protected_text=protected_text,
            tokens=[],
            is_translatable=any(item.is_translatable_candidate for item in source_items),
            requires_review=requires_review,
            notes=["Fallback block normalization was used because the original block could not be resolved."],
            warnings=[],
            metadata={},
        )

    def _has_visible_text(
        self,
        element: Any,
        item_by_path: dict[str, CandidateTextNode],
    ) -> bool:
        element_path = stable_element_path(element)
        return any(path.startswith(element_path + "/") for path in item_by_path)

    def _descendant_item_ids(
        self,
        element: Any,
        item_by_path: dict[str, CandidateTextNode],
    ) -> list[str]:
        element_path = stable_element_path(element)
        item_ids: list[str] = []
        for path, item in item_by_path.items():
            if path.startswith(element_path + "/"):
                item_ids.append(item.item_id)
        return item_ids


__all__ = ["ProtectedBlockResult", "TokenProtectionService"]
