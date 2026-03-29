from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from typing import Sequence

from ..core import combine_support_levels, count_support_levels, count_support_reasons
from ..core.enums import SupportLevel, TokenKind
from ..models import CandidateTextNode, ExtractionSummary, PackagePart, Segment, SegmentationSummary, Token
from ..ooxml import resolve_tree_path
from ..package import LoadedDocxPackage
from ..storage import stable_identifier
from .protection import ProtectedBlockResult, TokenProtectionService

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SegmentationResult:
    segments: tuple[Segment, ...]
    tokens: tuple[Token, ...]
    summary: SegmentationSummary


class SegmentationService:
    """Conservative logical segmentation built from extracted candidate OOXML text nodes."""

    def __init__(
        self,
        *,
        protection_service: TokenProtectionService | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._protection = protection_service or TokenProtectionService()
        self._logger = logger or LOGGER

    def segment(
        self,
        *,
        package: LoadedDocxPackage,
        items: Sequence[CandidateTextNode],
        extraction_summary: ExtractionSummary | None = None,
    ) -> SegmentationResult:
        ordered_blocks = self._group_blocks(items)
        segments: list[Segment] = []
        tokens: list[Token] = []

        for sequence_index, (part_name, block_xml_path, block_items) in enumerate(ordered_blocks):
            block_id = stable_identifier(package.doc_id, part_name, block_xml_path)
            part = package.get_part(part_name)
            paragraph = self._resolve_block_paragraph(package, part_name, block_xml_path)
            protected_block = self._protection.protect_block(
                doc_id=package.doc_id,
                part=part,
                paragraph=paragraph,
                block_id=block_id,
                block_xml_path=block_xml_path,
                source_items=block_items,
            )
            segment_id = stable_identifier(package.doc_id, part_name, block_id, str(sequence_index))
            segment = self._build_segment(
                segment_id=segment_id,
                part=part,
                sequence_index=sequence_index,
                block=protected_block,
                source_items=block_items,
            )
            segments.append(segment)
            tokens.extend(protected_block.tokens)

        for index, segment in enumerate(segments):
            previous_segment = segments[index - 1] if index > 0 else None
            next_segment = segments[index + 1] if index + 1 < len(segments) else None
            segment.previous_segment_id = previous_segment.segment_id if previous_segment else None
            segment.next_segment_id = next_segment.segment_id if next_segment else None
            segment.previous_block_id = previous_segment.block_id if previous_segment else None
            segment.next_block_id = next_segment.block_id if next_segment else None

        token_counts = Counter(token.kind.value for token in tokens)
        review_segment_ids = [segment.segment_id for segment in segments if segment.requires_review]
        summary = SegmentationSummary(
            extracted_node_count=extraction_summary.item_count if extraction_summary is not None else len(items),
            logical_segment_count=len(segments),
            token_count=len(tokens),
            token_counts_by_type=dict(sorted(token_counts.items())),
            review_segment_count=len(review_segment_ids),
            review_segment_ids=review_segment_ids,
            non_translatable_segment_count=len([segment for segment in segments if not segment.is_translatable]),
            support_counts_by_level=count_support_levels(segment.support_level for segment in segments),
            support_reason_counts=count_support_reasons(
                reason
                for segment in segments
                for reason in segment.support_reasons
            ),
            notes=[
                "Segments are conservative block-level paragraph units in this phase, including supported text-box paragraphs.",
                "Inline structural fidelity is preserved through tokens with exact OOXML anchor paths.",
                "Sentence-level splitting inside a paragraph is deferred until a later phase.",
                "Support-boundary classification is explicit: unsupported structures must not be treated as successfully handled.",
            ],
        )

        self._logger.info(
            "Built %d logical segment(s) from %d extracted node(s) with %d protected token(s).",
            summary.logical_segment_count,
            summary.extracted_node_count,
            summary.token_count,
        )
        return SegmentationResult(segments=tuple(segments), tokens=tuple(tokens), summary=summary)

    def _group_blocks(
        self,
        items: Sequence[CandidateTextNode],
    ) -> list[tuple[str, str, list[CandidateTextNode]]]:
        ordered: list[tuple[str, str, list[CandidateTextNode]]] = []
        seen: dict[tuple[str, str], int] = {}

        for item in items:
            block_xml_path = (
                item.metadata.paragraph_xml_path
                or (item.anchor.container_path[-1] if item.anchor.container_path else None)
                or item.anchor.xml_path
            )
            key = (item.part_name, block_xml_path)
            if key not in seen:
                seen[key] = len(ordered)
                ordered.append((item.part_name, block_xml_path, []))
            ordered[seen[key]][2].append(item)

        return ordered

    def _resolve_block_paragraph(
        self,
        package: LoadedDocxPackage,
        part_name: str,
        block_xml_path: str,
    ):
        root = package.read_xml_root(part_name)
        return resolve_tree_path(root, block_xml_path)

    def _build_segment(
        self,
        *,
        segment_id: str,
        part: PackagePart,
        sequence_index: int,
        block: ProtectedBlockResult,
        source_items: list[CandidateTextNode],
    ) -> Segment:
        notes = list(block.notes)
        warnings = list(block.warnings)
        support_reasons = self._support_reasons(source_items=source_items, tokens=block.tokens)
        support_level = combine_support_levels(support_reasons)
        if any(item.classification.value == "ambiguous" for item in source_items):
            warnings.append("Segment contains ambiguous inline text that may require manual review before translation.")
        highlight_colors = sorted(
            {
                item.metadata.highlight_color
                for item in source_items
                if item.metadata.highlight_color is not None
            }
        )
        if highlight_colors:
            notes.append(
                "Highlighted source text is present in this block; color semantics are not modeled yet and should be manually checked."
            )
        if "partial_highlight_semantics" in support_reasons:
            warnings.append("partial_highlight_semantics")
        if support_level == SupportLevel.UNSUPPORTED:
            warnings.append("unsupported_structure")

        metadata = {
            "part_role": part.role.value,
            "source_item_classifications": {item.item_id: item.classification.value for item in source_items},
            "token_count": len(block.tokens),
            "block_parent_kind": source_items[0].parent_block_type.value if source_items else None,
            "source_item_xml_paths": [item.anchor.xml_path for item in source_items],
            "contains_highlighted_text": bool(highlight_colors),
            "highlight_colors": highlight_colors,
            "support_level": support_level.value,
            "support_reasons": list(support_reasons),
        }

        return Segment(
            segment_id=segment_id,
            source_unit_ids=[item.item_id for item in source_items],
            source_item_ids=[item.item_id for item in source_items],
            part_name=part.part_name,
            block_id=block.block_id,
            block_xml_path=block.block_xml_path,
            sequence_index=sequence_index,
            source_text=block.plain_text,
            plain_source_text=block.plain_text,
            protected_text=block.protected_text,
            source_text_with_tokens=block.protected_text,
            token_ids=[token.token_id for token in block.tokens],
            tokens=list(block.tokens),
            is_translatable=block.is_translatable,
            requires_review=block.requires_review or bool(warnings),
            support_level=support_level,
            support_reasons=list(support_reasons),
            notes=list(dict.fromkeys(notes)),
            warnings=list(dict.fromkeys(warnings)),
            metadata=metadata,
        )

    def _support_reasons(
        self,
        *,
        source_items: list[CandidateTextNode],
        tokens: list[Token],
    ) -> list[str]:
        reasons: list[str] = []
        for item in source_items:
            reasons.extend(item.support_reasons)

        token_kinds = {token.kind for token in tokens}
        if TokenKind.HYPERLINK_START in token_kinds or TokenKind.HYPERLINK_END in token_kinds:
            reasons.append("partial_hyperlink")
        if TokenKind.BOOKMARK_START in token_kinds or TokenKind.BOOKMARK_END in token_kinds:
            reasons.append("partial_bookmark_span")
        if (
            TokenKind.FIELD_BEGIN in token_kinds
            or TokenKind.FIELD_SEPARATOR in token_kinds
            or TokenKind.FIELD_END in token_kinds
            or TokenKind.FIELD_CODE in token_kinds
        ):
            reasons.append("partial_field_structure")

        return list(dict.fromkeys(reasons))


__all__ = ["SegmentationResult", "SegmentationService"]
