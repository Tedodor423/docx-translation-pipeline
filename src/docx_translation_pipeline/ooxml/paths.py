from __future__ import annotations

from fnmatch import fnmatch
from pathlib import PurePosixPath

from ..core.enums import PartRole
from ..core.namespaces import OOXML_NAMESPACES

KNOWN_TRANSLATABLE_PART_PATTERNS: tuple[str, ...] = (
    "word/document.xml",
    "word/header*.xml",
    "word/footer*.xml",
    "word/footnotes.xml",
    "word/endnotes.xml",
    "word/comments.xml",
)

WORDPROCESSINGML_NAMESPACE = OOXML_NAMESPACES["w"]

RELATIONSHIP_TYPE_TO_ROLE: dict[str, PartRole] = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument": PartRole.DOCUMENT,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header": PartRole.HEADER,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer": PartRole.FOOTER,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes": PartRole.FOOTNOTE,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/endnotes": PartRole.ENDNOTE,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments": PartRole.COMMENT,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles": PartRole.STYLE,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering": PartRole.NUMBERING,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings": PartRole.SETTINGS,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/webSettings": PartRole.WEB_SETTINGS,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/fontTable": PartRole.FONT_TABLE,
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme": PartRole.THEME,
}

WORDPROCESSING_ROOT_TO_ROLE: dict[str, PartRole] = {
    "document": PartRole.DOCUMENT,
    "hdr": PartRole.HEADER,
    "ftr": PartRole.FOOTER,
    "footnotes": PartRole.FOOTNOTE,
    "endnotes": PartRole.ENDNOTE,
    "comments": PartRole.COMMENT,
}


def normalize_part_name(part_name: str) -> str:
    normalized = str(PurePosixPath(part_name))
    if normalized.startswith("/"):
        return normalized[1:]
    return normalized


def part_extension(part_name: str) -> str:
    return PurePosixPath(normalize_part_name(part_name)).suffix.lower()


def is_xml_part_name(part_name: str) -> bool:
    return part_extension(part_name) in {".xml", ".rels"}


def is_relationship_part(part_name: str) -> bool:
    normalized = normalize_part_name(part_name)
    return normalized.endswith(".rels") or "/_rels/" in normalized


def classify_part_role(
    part_name: str,
    *,
    relationship_type: str | None = None,
    root_namespace: str | None = None,
    root_local_name: str | None = None,
) -> PartRole:
    normalized = normalize_part_name(part_name)

    if relationship_type and relationship_type in RELATIONSHIP_TYPE_TO_ROLE:
        return RELATIONSHIP_TYPE_TO_ROLE[relationship_type]

    if normalized.startswith("docProps/"):
        return PartRole.PROPERTIES
    if normalized.startswith("word/media/"):
        return PartRole.MEDIA
    if normalized.startswith("word/embeddings/"):
        return PartRole.EMBEDDING
    if normalized.startswith("customXml/"):
        return PartRole.CUSTOM_XML
    if is_relationship_part(normalized):
        return PartRole.RELATIONSHIPS
    if normalized == "word/document.xml":
        return PartRole.DOCUMENT
    if fnmatch(normalized, "word/header*.xml"):
        return PartRole.HEADER
    if fnmatch(normalized, "word/footer*.xml"):
        return PartRole.FOOTER
    if normalized == "word/footnotes.xml":
        return PartRole.FOOTNOTE
    if normalized == "word/endnotes.xml":
        return PartRole.ENDNOTE
    if normalized == "word/comments.xml":
        return PartRole.COMMENT
    if normalized == "word/styles.xml":
        return PartRole.STYLE
    if normalized == "word/numbering.xml":
        return PartRole.NUMBERING
    if normalized == "word/settings.xml":
        return PartRole.SETTINGS
    if normalized == "word/webSettings.xml":
        return PartRole.WEB_SETTINGS
    if normalized == "word/fontTable.xml":
        return PartRole.FONT_TABLE
    if normalized.startswith("word/theme/"):
        return PartRole.THEME
    if root_namespace == WORDPROCESSINGML_NAMESPACE and root_local_name in WORDPROCESSING_ROOT_TO_ROLE:
        return WORDPROCESSING_ROOT_TO_ROLE[root_local_name]
    return PartRole.OTHER


def minimum_text_bearing_reason(
    part_name: str,
    *,
    relationship_type: str | None = None,
    root_namespace: str | None = None,
    root_local_name: str | None = None,
) -> str | None:
    normalized = normalize_part_name(part_name)
    for pattern in KNOWN_TRANSLATABLE_PART_PATTERNS:
        if fnmatch(normalized, pattern):
            return f"matched known text-bearing pattern '{pattern}'"

    role = classify_part_role(
        normalized,
        relationship_type=relationship_type,
        root_namespace=root_namespace,
        root_local_name=root_local_name,
    )
    if role in {
        PartRole.DOCUMENT,
        PartRole.HEADER,
        PartRole.FOOTER,
        PartRole.FOOTNOTE,
        PartRole.ENDNOTE,
        PartRole.COMMENT,
    }:
        return f"classified as text-bearing role '{role.value}'"

    if root_namespace == WORDPROCESSINGML_NAMESPACE and root_local_name in WORDPROCESSING_ROOT_TO_ROLE:
        return f"wordprocessing root '{root_local_name}' is a text-bearing candidate"

    return None
