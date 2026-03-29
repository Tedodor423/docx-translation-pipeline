from __future__ import annotations

from typing import Any, Iterable

from ..core.namespaces import OOXML_NAMESPACES
from .xml import split_tag

WORDPROCESSINGML_NAMESPACE = OOXML_NAMESPACES["w"]
PREFIX_BY_NAMESPACE = {namespace: prefix for prefix, namespace in OOXML_NAMESPACES.items()}


def local_name(element: Any) -> str | None:
    _, name = split_tag(getattr(element, "tag", None))
    return name


def element_matches(element: Any, namespace: str, *names: str) -> bool:
    element_namespace, element_local_name = split_tag(getattr(element, "tag", None))
    return element_namespace == namespace and element_local_name in names


def nearest_ancestor(element: Any, namespace: str, *names: str) -> Any | None:
    for ancestor in element.iterancestors():
        if element_matches(ancestor, namespace, *names):
            return ancestor
    return None


def has_ancestor(element: Any, namespace: str, *names: str) -> bool:
    return nearest_ancestor(element, namespace, *names) is not None


def ancestor_local_names(element: Any) -> list[str]:
    chain = list(reversed(list(element.iterancestors()))) + [element]
    names: list[str] = []
    for item in chain:
        _, name = split_tag(getattr(item, "tag", None))
        if name is not None:
            names.append(name)
    return names


def _prefixed_name(element: Any) -> str:
    namespace, name = split_tag(getattr(element, "tag", None))
    if name is None:
        return "*"
    if namespace is None:
        return name
    prefix = PREFIX_BY_NAMESPACE.get(namespace)
    return f"{prefix}:{name}" if prefix else f"{{{namespace}}}{name}"


def stable_element_path(element: Any) -> str:
    path_elements = list(reversed(list(element.iterancestors()))) + [element]
    segments: list[str] = []
    for item in path_elements:
        parent = item.getparent()
        if parent is None:
            segments.append(f"/{_prefixed_name(item)}[1]")
            continue
        same_tag_siblings = [sibling for sibling in parent if sibling.tag == item.tag]
        position = same_tag_siblings.index(item) + 1
        segments.append(f"/{_prefixed_name(item)}[{position}]")
    return "".join(segments)


def text_nodes(root: Any) -> Iterable[Any]:
    return root.xpath(".//w:t", namespaces=OOXML_NAMESPACES)


def resolve_tree_path(root: Any, path: str) -> Any | None:
    matches = root.getroottree().xpath(path, namespaces=OOXML_NAMESPACES)
    if not matches:
        return None
    return matches[0]


def paragraph_map(root: Any) -> dict[str, int]:
    mapping: dict[str, int] = {}
    paragraphs = root.xpath(".//w:p[not(ancestor::w:txbxContent)]", namespaces=OOXML_NAMESPACES)
    for index, paragraph in enumerate(paragraphs):
        mapping[stable_element_path(paragraph)] = index
    return mapping


def run_index_in_paragraph(paragraph: Any, run: Any) -> int | None:
    runs = paragraph.xpath(".//w:r[not(ancestor::w:txbxContent)]", namespaces=OOXML_NAMESPACES)
    for index, candidate in enumerate(runs):
        if candidate is run:
            return index
    return None


def text_index_in_run(run: Any, text_element: Any) -> int | None:
    texts = run.xpath("./w:t", namespaces=OOXML_NAMESPACES)
    for index, candidate in enumerate(texts):
        if candidate is text_element:
            return index
    return None


def nearest_run_properties(element: Any) -> Any | None:
    run = nearest_ancestor(element, WORDPROCESSINGML_NAMESPACE, "r")
    if run is None:
        return None
    return run.find("./w:rPr", namespaces=OOXML_NAMESPACES)


def run_is_hidden(element: Any) -> bool:
    run_properties = nearest_run_properties(element)
    if run_properties is None:
        return False
    return any(
        run_properties.find(f"./w:{tag_name}", namespaces=OOXML_NAMESPACES) is not None
        for tag_name in ("vanish", "webHidden", "specVanish")
    )


def run_highlight(element: Any) -> str | None:
    run_properties = nearest_run_properties(element)
    if run_properties is None:
        return None
    highlight = run_properties.find("./w:highlight", namespaces=OOXML_NAMESPACES)
    if highlight is None:
        return None
    value = highlight.get(f"{{{WORDPROCESSINGML_NAMESPACE}}}val") or highlight.get("val")
    return value or "default"


def table_position(table_cell: Any) -> list[int]:
    row = nearest_ancestor(table_cell, WORDPROCESSINGML_NAMESPACE, "tr")
    table = nearest_ancestor(table_cell, WORDPROCESSINGML_NAMESPACE, "tbl")
    if row is None or table is None:
        return []

    rows = [candidate for candidate in table if element_matches(candidate, WORDPROCESSINGML_NAMESPACE, "tr")]
    row_index = rows.index(row) if row in rows else -1

    cells = [candidate for candidate in row if element_matches(candidate, WORDPROCESSINGML_NAMESPACE, "tc")]
    cell_index = cells.index(table_cell) if table_cell in cells else -1

    body_parent = table.getparent()
    if body_parent is None:
        return [row_index, cell_index]

    tables = [
        candidate
        for candidate in body_parent.xpath("./w:tbl", namespaces=OOXML_NAMESPACES)
        if candidate.getparent() is body_parent
    ]
    table_index = tables.index(table) if table in tables else -1
    return [table_index, row_index, cell_index]


__all__ = [
    "WORDPROCESSINGML_NAMESPACE",
    "ancestor_local_names",
    "element_matches",
    "has_ancestor",
    "local_name",
    "nearest_ancestor",
    "paragraph_map",
    "resolve_tree_path",
    "nearest_run_properties",
    "run_highlight",
    "run_is_hidden",
    "run_index_in_paragraph",
    "stable_element_path",
    "table_position",
    "text_index_in_run",
    "text_nodes",
]
