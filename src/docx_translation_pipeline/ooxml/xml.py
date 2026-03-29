from __future__ import annotations

from typing import Any

from ..core.namespaces import OOXML_NAMESPACES
from ..exceptions import PipelineError

try:
    from lxml import etree
except ModuleNotFoundError:  # pragma: no cover - environment-dependent
    etree = None


def require_lxml() -> Any:
    if etree is None:
        raise PipelineError(
            "lxml is required for OOXML XML processing but is not installed in the current environment."
        )
    return etree


def make_xml_parser() -> Any:
    etree_module = require_lxml()
    return etree_module.XMLParser(
        remove_blank_text=False,
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        recover=False,
        huge_tree=True,
        ns_clean=False,
    )


def parse_xml_bytes(data: bytes) -> Any:
    etree_module = require_lxml()
    return etree_module.fromstring(data, parser=make_xml_parser())


def serialize_xml(element: Any) -> bytes:
    etree_module = require_lxml()
    return etree_module.tostring(
        element,
        encoding="UTF-8",
        xml_declaration=True,
        standalone=False,
    )


def split_tag(tag: str | None) -> tuple[str | None, str | None]:
    if not tag:
        return None, None
    if tag.startswith("{") and "}" in tag:
        namespace, local_name = tag[1:].split("}", 1)
        return namespace, local_name
    return None, tag


__all__ = [
    "OOXML_NAMESPACES",
    "make_xml_parser",
    "parse_xml_bytes",
    "require_lxml",
    "serialize_xml",
    "split_tag",
]
