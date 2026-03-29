from __future__ import annotations

from dataclasses import dataclass

import regex

from ..core.enums import ExtractionDisposition

KNOWN_ABBREVIATIONS = frozenset({"AC", "DC", "Wi-Fi", "CAN", "ADD", "ETCS", "GPS", "HVAC"})

PROJECT_LABEL_PATTERN = regex.compile(r"^(?:HV|VV)\d+\.\d+$")
DEVICE_CODE_PATTERN = regex.compile(r"^-[A-Z]+\d+(?:\.\d+)?$")
SCREEN_ID_PATTERN = regex.compile(r"^P\d{3,}$")
PURE_NUMERIC_PATTERN = regex.compile(r"^[\d\s.,:/%()+\-]+$")
CODE_LIKE_PATTERN = regex.compile(r"^[A-Z]{1,8}\d{1,6}(?:[./_-][A-Z0-9]{1,8})*$")
UPPERCASE_TOKEN_PATTERN = regex.compile(r"^[A-Z]{2,8}$")


@dataclass(frozen=True, slots=True)
class ClassifiedText:
    disposition: ExtractionDisposition
    reason: str


class CandidateNodeClassifier:
    """Conservative exact-match classifier for pre-segmentation text nodes."""

    def classify(self, text: str) -> ClassifiedText:
        normalized = text.strip()
        if not normalized:
            return ClassifiedText(ExtractionDisposition.AMBIGUOUS, "empty_or_whitespace")

        if normalized in KNOWN_ABBREVIATIONS:
            return ClassifiedText(ExtractionDisposition.PROTECTED, "known_abbreviation")
        if PROJECT_LABEL_PATTERN.fullmatch(normalized):
            return ClassifiedText(ExtractionDisposition.PROTECTED, "project_vehicle_label")
        if DEVICE_CODE_PATTERN.fullmatch(normalized):
            return ClassifiedText(ExtractionDisposition.PROTECTED, "device_or_item_code")
        if SCREEN_ID_PATTERN.fullmatch(normalized):
            return ClassifiedText(ExtractionDisposition.PROTECTED, "screen_identifier")
        if PURE_NUMERIC_PATTERN.fullmatch(normalized):
            return ClassifiedText(ExtractionDisposition.PROTECTED, "pure_numeric_or_control")
        if CODE_LIKE_PATTERN.fullmatch(normalized):
            return ClassifiedText(ExtractionDisposition.AMBIGUOUS, "standalone_code_like_identifier")
        if UPPERCASE_TOKEN_PATTERN.fullmatch(normalized):
            return ClassifiedText(ExtractionDisposition.AMBIGUOUS, "unknown_uppercase_token")

        return ClassifiedText(ExtractionDisposition.TRANSLATABLE, "default_translatable")


__all__ = ["CandidateNodeClassifier", "ClassifiedText", "KNOWN_ABBREVIATIONS"]
