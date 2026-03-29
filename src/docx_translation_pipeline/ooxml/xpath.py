from __future__ import annotations

from typing import Any

VISIBLE_TEXT_XPATHS: tuple[str, ...] = (
    ".//w:t",
    ".//w:txbxContent//w:t",
)

FIELD_INSTRUCTION_XPATH = ".//w:instrText"


def element_tree_path(element: Any) -> str:
    """Return a stable lxml tree path for future node-addressing work."""

    tree = element.getroottree()
    return tree.getpath(element)
