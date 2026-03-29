from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from ..core import combine_support_levels, count_support_levels, count_support_reasons
from ..core.enums import ContainerKind, ExtractionDisposition, PartRole
from ..core.namespaces import OOXML_NAMESPACES
from ..exceptions import PipelineError
from ..models import (
    CandidateNodeMetadata,
    CandidateTextNode,
    ExtractionSummary,
    HyperlinkRef,
    PackagePart,
    TextAnchor,
)
from ..ooxml import (
    WORDPROCESSINGML_NAMESPACE,
    ancestor_local_names,
    has_ancestor,
    nearest_ancestor,
    paragraph_map,
    run_index_in_paragraph,
    run_highlight,
    run_is_hidden,
    stable_element_path,
    table_position,
    text_index_in_run,
    text_nodes,
)
from ..package import LoadedDocxPackage, PackageRelationship
from ..storage import stable_identifier
from .classification import CandidateNodeClassifier

LOGGER = logging.getLogger(__name__)

SUPPORTED_EXTRACTION_ROLES = {
    PartRole.DOCUMENT,
    PartRole.HEADER,
    PartRole.FOOTER,
    PartRole.FOOTNOTE,
    PartRole.ENDNOTE,
}

SKIPPED_CONTEXT_NAMES = {"sdt", "sdtContent"}


@dataclass(frozen=True, slots=True)
class ExtractedCandidateNodes:
    items: tuple[CandidateTextNode, ...]
    summary: ExtractionSummary


class CandidateNodeExtractor:
    """Extract one candidate record per visible OOXML text node."""

    def __init__(
        self,
        *,
        classifier: CandidateNodeClassifier | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._classifier = classifier or CandidateNodeClassifier()
        self._logger = logger or LOGGER

    def extract(
        self,
        *,
        package: LoadedDocxPackage,
        parts: Sequence[PackagePart],
    ) -> ExtractedCandidateNodes:
        summary = ExtractionSummary(
            supported_part_count=len([part for part in parts if part.role in SUPPORTED_EXTRACTION_ROLES]),
        )
        items: list[CandidateTextNode] = []
        relationship_lookup = self._relationship_lookup(package.relationships)

        for part in parts:
            if part.role not in SUPPORTED_EXTRACTION_ROLES:
                summary.skipped_part_names.append(part.part_name)
                if part.role == PartRole.COMMENT:
                    summary.skipped_support_reason_counts["unsupported_comment"] = (
                        summary.skipped_support_reason_counts.get("unsupported_comment", 0) + 1
                    )
                continue

            root = package.read_xml_root(part.part_name)
            paragraph_indexes = paragraph_map(root)
            part_item_count_before = len(items)

            for text_element in text_nodes(root):
                skip_reason = self._skip_reason(text_element)
                if skip_reason == "whitespace":
                    summary.skipped_whitespace_count += 1
                    continue
                if skip_reason == "non_visible":
                    summary.skipped_non_visible_count += 1
                    continue
                if skip_reason is not None:
                    summary.skipped_unsupported_context_count += 1
                    summary.skipped_support_reason_counts[skip_reason] = (
                        summary.skipped_support_reason_counts.get(skip_reason, 0) + 1
                    )
                    continue

                candidate = self._build_candidate(
                    package=package,
                    part=part,
                    text_element=text_element,
                    paragraph_indexes=paragraph_indexes,
                    relationship_lookup=relationship_lookup,
                )
                items.append(candidate)

            if len(items) > part_item_count_before:
                summary.extracted_part_count += 1

        summary.item_count = len(items)
        summary.translatable_count = len(
            [item for item in items if item.classification == ExtractionDisposition.TRANSLATABLE]
        )
        summary.protected_count = len([item for item in items if item.classification == ExtractionDisposition.PROTECTED])
        summary.ambiguous_count = len([item for item in items if item.classification == ExtractionDisposition.AMBIGUOUS])
        summary.support_counts_by_level = count_support_levels(item.support_level for item in items)
        summary.support_reason_counts = count_support_reasons(
            reason
            for item in items
            for reason in item.support_reasons
        )
        summary.skipped_notes = [
            "Logical translation segmentation has not been performed yet.",
            "Candidate extraction currently skips text boxes, content controls, deleted text, hidden text, and field instructions.",
            "Comments are discovered at package level but not extracted in this phase.",
        ]

        self._logger.info(
            "Extracted %d candidate text node(s) from %d supported OOXML part(s).",
            summary.item_count,
            summary.extracted_part_count,
        )
        return ExtractedCandidateNodes(items=tuple(items), summary=summary)

    def _build_candidate(
        self,
        *,
        package: LoadedDocxPackage,
        part: PackagePart,
        text_element: Any,
        paragraph_indexes: dict[str, int],
        relationship_lookup: dict[tuple[str, str], PackageRelationship],
    ) -> CandidateTextNode:
        raw_text = text_element.text or ""
        normalized_text = raw_text.strip()
        classification = self._classifier.classify(normalized_text)

        run = nearest_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "r")
        paragraph = nearest_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "p")
        text_box = nearest_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "txbxContent")
        table = nearest_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "tbl")
        row = nearest_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "tr")
        table_cell = nearest_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "tc")
        hyperlink = nearest_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "hyperlink")

        paragraph_path = stable_element_path(paragraph) if paragraph is not None else None
        text_box_path = stable_element_path(text_box) if text_box is not None else None
        table_path = stable_element_path(table) if table is not None else None
        row_path = stable_element_path(row) if row is not None else None
        table_cell_path = stable_element_path(table_cell) if table_cell is not None else None
        run_path = stable_element_path(run) if run is not None else None
        text_path = stable_element_path(text_element)

        if text_box is not None:
            parent_block_type = ContainerKind.TEXT_BOX
        elif table_cell is not None:
            parent_block_type = ContainerKind.TABLE_CELL
        else:
            parent_block_type = ContainerKind.PARAGRAPH
        container_path = [path for path in [text_box_path, table_cell_path, paragraph_path] if path]

        anchor = TextAnchor(
            part_name=part.part_name,
            container_kind=parent_block_type,
            xml_path=text_path,
            container_path=container_path,
            run_xml_path=run_path,
            paragraph_index=paragraph_indexes.get(paragraph_path) if paragraph_path is not None else None,
            table_position=table_position(table_cell) if table_cell is not None else [],
            character_start=0,
            character_end=len(raw_text),
            hyperlink=self._hyperlink_ref(
                part_name=part.part_name,
                hyperlink=hyperlink,
                relationship_lookup=relationship_lookup,
            ),
            metadata={
                "part_role": part.role.value,
            },
        )

        metadata = CandidateNodeMetadata(
            paragraph_xml_path=paragraph_path,
            text_box_xml_path=text_box_path,
            table_xml_path=table_path,
            table_row_xml_path=row_path,
            table_cell_xml_path=table_cell_path,
            run_index_in_paragraph=run_index_in_paragraph(paragraph, run) if paragraph is not None and run is not None else None,
            text_index_in_run=text_index_in_run(run, text_element) if run is not None else None,
            xml_space_preserve=text_element.get("{http://www.w3.org/XML/1998/namespace}space") == "preserve",
            highlight_color=run_highlight(text_element),
            in_table=table_cell is not None,
            in_text_box=text_box is not None,
            in_hyperlink=hyperlink is not None,
            ancestor_tags=ancestor_local_names(text_element),
        )

        support_reasons = self._support_reasons(part=part, metadata=metadata)
        support_level = combine_support_levels(support_reasons)

        item_id = stable_identifier(package.doc_id, part.part_name, text_path)
        return CandidateTextNode(
            item_id=item_id,
            part_name=part.part_name,
            part_role=part.role,
            anchor=anchor,
            raw_text=raw_text,
            normalized_text=normalized_text,
            parent_block_type=parent_block_type,
            classification=classification.disposition,
            is_translatable_candidate=classification.disposition == ExtractionDisposition.TRANSLATABLE,
            classification_reason=classification.reason,
            support_level=support_level,
            support_reasons=support_reasons,
            metadata=metadata,
        )

    def _skip_reason(self, text_element: Any) -> str | None:
        raw_text = text_element.text or ""
        if not raw_text.strip():
            return "whitespace"
        if has_ancestor(text_element, WORDPROCESSINGML_NAMESPACE, "del"):
            return "non_visible"
        if run_is_hidden(text_element):
            return "non_visible"
        ancestors = ancestor_local_names(text_element)
        if "txbxContent" in ancestors:
            return None
        if "textbox" in ancestors:
            return "unsupported_textbox"
        if "textBox" in ancestors:
            return "unsupported_textbox"
        if "sdt" in ancestors or "sdtContent" in ancestors:
            return "unsupported_content_control"
        if "txbx" in ancestors:
            return "unsupported_textbox"
        if any(tag in {"wsp", "wordprocessingShape"} for tag in ancestors):
            return "unsupported_shape_text"
        if any(tag in SKIPPED_CONTEXT_NAMES for tag in ancestors):
            return "unsupported_structure"
        return None

    def _support_reasons(
        self,
        *,
        part: PackagePart,
        metadata: CandidateNodeMetadata,
    ) -> list[str]:
        reasons: list[str] = []
        if metadata.in_text_box:
            reasons.append("partial_textbox")
        if metadata.in_table:
            reasons.append("fully_supported_table")
        elif part.role in {PartRole.HEADER, PartRole.FOOTER}:
            reasons.append("fully_supported_header_footer")
        elif part.role in {PartRole.FOOTNOTE, PartRole.ENDNOTE}:
            reasons.append("fully_supported_footnote_endnote")
        else:
            reasons.append("fully_supported_plain_paragraph")

        if metadata.in_hyperlink:
            reasons.append("partial_hyperlink")
        if metadata.highlight_color is not None:
            reasons.append("partial_highlight_semantics")

        return list(dict.fromkeys(reasons))

    def _relationship_lookup(
        self,
        relationships: Iterable[PackageRelationship],
    ) -> dict[tuple[str, str], PackageRelationship]:
        return {
            (relationship.source_part_name, relationship.relationship_id): relationship
            for relationship in relationships
            if relationship.relationship_id
        }

    def _hyperlink_ref(
        self,
        *,
        part_name: str,
        hyperlink: Any | None,
        relationship_lookup: dict[tuple[str, str], PackageRelationship],
    ) -> HyperlinkRef | None:
        if hyperlink is None:
            return None

        relationship_id = hyperlink.get(f"{{{OOXML_NAMESPACES['r']}}}id")
        anchor = hyperlink.get(f"{{{OOXML_NAMESPACES['w']}}}anchor")

        relationship = relationship_lookup.get((part_name, relationship_id or ""))
        target: str | None = None
        is_external: bool | None = None
        if relationship is not None:
            target = relationship.target if relationship.target_mode else relationship.target_part_name
            is_external = (relationship.target_mode or "").lower() == "external"

        return HyperlinkRef(
            relationship_id=relationship_id,
            anchor=anchor,
            target=target,
            is_external=is_external,
        )


__all__ = ["CandidateNodeExtractor", "ExtractedCandidateNodes", "SUPPORTED_EXTRACTION_ROLES"]
