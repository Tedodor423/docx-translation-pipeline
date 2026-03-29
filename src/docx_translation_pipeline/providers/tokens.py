from __future__ import annotations

import regex


PLACEHOLDER_PATTERN = regex.compile(r"\{\{[A-Z0-9_]+\}\}")


def extract_placeholder_tokens(text: str) -> list[str]:
    return PLACEHOLDER_PATTERN.findall(text)
