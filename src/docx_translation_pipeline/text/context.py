from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

import regex

from ..core.enums import TokenKind
from ..models import (
    AbbreviationEntry,
    AbbreviationHint,
    ContextBuildSummary,
    MatchedTerminologyEntry,
    ProtectedStringMatch,
    ProtectedTermEntry,
    Segment,
    TerminologyEntry,
    TerminologyResources,
    TranslationContextPackage,
)
from ..storage import stable_identifier

LOGGER = logging.getLogger(__name__)

_TOKEN_BOUNDARY_PATTERN = regex.compile(r"[\p{L}\p{N}_]")
_HEADING_TEXT_PATTERN = regex.compile(r"^[\p{L}\p{N}\s/(),:+\-]{1,80}$")

@dataclass(frozen=True, slots=True)
class _ScoredMatch:
    start: int
    end: int
    priority: int
    value: Any


@dataclass(frozen=True, slots=True)
class BuiltContextPackages:
    items: tuple[TranslationContextPackage, ...]
    summary: ContextBuildSummary
    resources: TerminologyResources


class ContextBuilderService:
    """Build conservative translation context packages from logical segments and terminology resources."""

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._logger = logger or LOGGER

    def build(
        self,
        *,
        segments: Sequence[Segment],
        resources: TerminologyResources,
        source_language: str,
        target_language: str,
        context_window_chars: int = 160,
    ) -> BuiltContextPackages:
        packages: list[TranslationContextPackage] = []
        matched_terminology_count = 0
        matched_protected_count = 0
        risky_segment_count = 0

        for index, segment in enumerate(segments):
            plain_text = segment.plain_source_text or segment.source_text
            protected_matches = self._protected_matches(segment, plain_text, resources)
            terminology_matches = self._terminology_matches(plain_text, resources, protected_matches)
            abbreviation_hints = self._abbreviation_hints(plain_text, resources, protected_matches)
            previous_segment_text = self._compact_context(
                segments[index - 1].plain_source_text if index > 0 else None,
                max_chars=context_window_chars,
            )
            next_segment_text = self._compact_context(
                segments[index + 1].plain_source_text if index + 1 < len(segments) else None,
                max_chars=context_window_chars,
            )
            chapter_section_hint = self._chapter_section_hint(segments, index)
            warnings = self._warnings(segment, terminology_matches, protected_matches)
            translation_instructions = self._instructions(
                segment=segment,
                resources=resources,
                protected_matches=protected_matches,
                terminology_matches=terminology_matches,
                source_language=source_language,
                target_language=target_language,
            )

            package = TranslationContextPackage(
                segment_id=segment.segment_id,
                part_name=segment.part_name,
                block_id=segment.block_id,
                source_text_with_tokens=segment.source_text_with_tokens or segment.protected_text,
                plain_source_text=plain_text,
                previous_segment_text=previous_segment_text,
                next_segment_text=next_segment_text,
                chapter_section_hint=chapter_section_hint,
                matched_terminology=terminology_matches,
                abbreviation_hints=abbreviation_hints,
                protected_strings=protected_matches,
                translation_instructions=translation_instructions,
                warnings=warnings,
                metadata={
                    "part_role": segment.metadata.get("part_role"),
                    "block_parent_kind": segment.metadata.get("block_parent_kind"),
                    "token_count": len(segment.tokens),
                    "requires_review": segment.requires_review,
                    "contains_highlighted_text": segment.metadata.get("contains_highlighted_text", False),
                    "highlight_colors": segment.metadata.get("highlight_colors", []),
                    "abbreviation_hint_count": len(abbreviation_hints),
                    "global_translation_note_count": len(resources.translation_notes),
                    "annotation_glossary_count": len(resources.annotation_glossary),
                },
            )
            packages.append(package)
            matched_terminology_count += len(terminology_matches)
            matched_protected_count += len(protected_matches)
            if warnings:
                risky_segment_count += 1

        summary = ContextBuildSummary(
            segment_count=len(segments),
            context_count=len(packages),
            loaded_terminology_count=len(self._effective_terminology_entries(resources)),
            loaded_protected_term_count=len(self._effective_protected_terms(resources)),
            loaded_abbreviation_count=len(resources.abbreviations),
            matched_terminology_count=matched_terminology_count,
            matched_protected_count=matched_protected_count,
            risky_segment_count=risky_segment_count,
            notes=list(
                dict.fromkeys(
                    [
                        "Chapter/section hints use a conservative short-heading heuristic and may be null.",
                        "Terminology matches use longest non-overlapping phrase selection after protected-span filtering.",
                        "Global translation conventions, when provided, are passed through to every translation batch.",
                        *resources.notes,
                    ]
                )
            ),
        )

        self._logger.info(
            "Built %d translation context package(s) with %d terminology match(es) and %d protected match(es).",
            summary.context_count,
            summary.matched_terminology_count,
            summary.matched_protected_count,
        )
        return BuiltContextPackages(items=tuple(packages), summary=summary, resources=resources)

    def _protected_matches(
        self,
        segment: Segment,
        text: str,
        resources: TerminologyResources,
    ) -> list[ProtectedStringMatch]:
        token_matches, occupied_spans = self._token_protected_matches(segment, text)
        scored_matches: list[_ScoredMatch] = []

        for entry in self._effective_protected_terms(resources):
            for start, end, matched_text in self._iter_entry_matches(text, entry):
                if self._overlaps_any(start, end, occupied_spans):
                    continue
                scored_matches.append(
                    _ScoredMatch(
                        start=start,
                        end=end,
                        priority=3 if entry.source_file == "<built-in>" else 4,
                        value=ProtectedStringMatch(
                            entry_id=entry.entry_id,
                            text=matched_text,
                            normalized_text=matched_text.strip(),
                            preserve_reason=entry.preserve_reason,
                            match_start=start,
                            match_end=end,
                            case_sensitive=entry.case_sensitive,
                            source_file=entry.source_file,
                            source_kind=entry.metadata.get("resource_type", "protected_term"),
                            metadata={
                                "match_kind": entry.match_kind,
                                "notes": entry.notes,
                            },
                        ),
                    )
                )

        selected = token_matches + self._select_non_overlapping(scored_matches, occupied_spans)
        deduped: list[ProtectedStringMatch] = []
        seen: set[tuple[str, int | None, int | None, str]] = set()
        for match in selected:
            key = (match.text, match.match_start, match.match_end, match.preserve_reason)
            if key in seen:
                continue
            seen.add(key)
            deduped.append(match)
        return deduped

    def _token_protected_matches(
        self,
        segment: Segment,
        text: str,
    ) -> tuple[list[ProtectedStringMatch], list[tuple[int, int]]]:
        matches: list[ProtectedStringMatch] = []
        occupied_spans: list[tuple[int, int]] = []
        cursor = 0

        for token in segment.tokens:
            if token.kind not in {TokenKind.PROTECTED_IDENTIFIER, TokenKind.ABBREVIATION}:
                continue

            match_start: int | None = None
            match_end: int | None = None
            if token.source_text:
                index = text.find(token.source_text, cursor)
                if index >= 0:
                    match_start = index
                    match_end = index + len(token.source_text)
                    cursor = match_end
                    occupied_spans.append((match_start, match_end))

            matches.append(
                ProtectedStringMatch(
                    entry_id=token.token_id,
                    text=token.source_text,
                    normalized_text=token.source_text.strip(),
                    preserve_reason=token.preserve_reason,
                    match_start=match_start,
                    match_end=match_end,
                    case_sensitive=True,
                    source_kind="segment_token",
                    token_ids=[token.token_id],
                    metadata={"token_kind": token.kind.value},
                )
            )
        return matches, occupied_spans

    def _terminology_matches(
        self,
        text: str,
        resources: TerminologyResources,
        protected_matches: Sequence[ProtectedStringMatch],
    ) -> list[MatchedTerminologyEntry]:
        occupied_spans = [
            (match.match_start, match.match_end)
            for match in protected_matches
            if match.match_start is not None and match.match_end is not None
        ]
        scored_matches: list[_ScoredMatch] = []

        for entry in self._effective_terminology_entries(resources):
            for start, end, matched_text in self._iter_entry_matches(text, entry):
                if self._overlaps_any(start, end, occupied_spans):
                    continue
                scored_matches.append(
                    _ScoredMatch(
                        start=start,
                        end=end,
                        priority=5,
                        value=MatchedTerminologyEntry(
                            entry_id=entry.entry_id,
                            source_term=entry.source_term,
                            target_term=entry.target_term,
                            matched_text=matched_text,
                            match_start=start,
                            match_end=end,
                            notes=entry.notes,
                            forbidden_alternatives=list(entry.forbidden_alternatives),
                            case_sensitive=entry.case_sensitive,
                            source_file=entry.source_file,
                            metadata=dict(entry.metadata),
                        ),
                    )
                )
        return self._select_non_overlapping(scored_matches, occupied_spans)

    def _effective_terminology_entries(self, resources: TerminologyResources) -> list[TerminologyEntry]:
        entries = list(resources.terminology_entries)
        for entry in resources.abbreviations:
            if entry.preserve_source or not entry.target_term:
                continue
            entries.append(
                TerminologyEntry(
                    entry_id=stable_identifier(entry.entry_id, "mapped-abbreviation"),
                    source_term=entry.source_term,
                    target_term=entry.target_term,
                    notes=entry.notes or "Document-specific abbreviation mapping.",
                    forbidden_alternatives=[],
                    case_sensitive=entry.case_sensitive,
                    source_file=entry.source_file,
                    metadata={**entry.metadata, "entry_type": "abbreviation_mapping"},
                )
            )
        return entries

    def _abbreviation_hints(
        self,
        text: str,
        resources: TerminologyResources,
        protected_matches: Sequence[ProtectedStringMatch],
    ) -> list[AbbreviationHint]:
        occupied_spans = [
            (match.match_start, match.match_end)
            for match in protected_matches
            if match.match_start is not None and match.match_end is not None
        ]
        hints: list[AbbreviationHint] = []
        seen: set[tuple[str, int, int]] = set()
        for entry in resources.abbreviations:
            if entry.preserve_source or not entry.target_term:
                continue
            pattern = self._exact_pattern(entry.source_term)
            flags = 0 if entry.case_sensitive else regex.IGNORECASE
            for match in regex.finditer(pattern, text, flags=flags):
                start = match.start()
                end = match.end()
                if self._overlaps_any(start, end, occupied_spans):
                    continue
                key = (entry.entry_id, start, end)
                if key in seen:
                    continue
                seen.add(key)
                hints.append(
                    AbbreviationHint(
                        entry_id=entry.entry_id,
                        source_term=entry.source_term,
                        target_term=entry.target_term,
                        matched_text=match.group(0),
                        match_start=start,
                        match_end=end,
                        notes=entry.notes,
                        case_sensitive=entry.case_sensitive,
                        source_file=entry.source_file,
                        metadata=dict(entry.metadata),
                    )
                )
        return hints

    def _effective_protected_terms(self, resources: TerminologyResources) -> list[ProtectedTermEntry]:
        entries = list(resources.protected_terms)
        for abbreviation in resources.abbreviations:
            if not abbreviation.preserve_source:
                continue
            entries.append(
                ProtectedTermEntry(
                    entry_id=stable_identifier(abbreviation.entry_id, "protected-abbreviation"),
                    source_term=abbreviation.source_term,
                    preserve_reason="Immutable abbreviation remains unchanged.",
                    notes=abbreviation.notes,
                    case_sensitive=abbreviation.case_sensitive,
                    match_kind="exact",
                    source_file=abbreviation.source_file,
                    metadata={**abbreviation.metadata, "resource_type": "immutable_abbreviation"},
                )
            )
        return entries

    def _iter_entry_matches(
        self,
        text: str,
        entry: TerminologyEntry | ProtectedTermEntry,
    ) -> Iterable[tuple[int, int, str]]:
        if isinstance(entry, ProtectedTermEntry) and entry.match_kind == "regex":
            pattern = entry.pattern or entry.source_term
        else:
            pattern = self._exact_pattern(entry.source_term)

        flags = 0 if entry.case_sensitive else regex.IGNORECASE
        for match in regex.finditer(pattern, text, flags=flags):
            yield match.start(), match.end(), match.group(0)

    def _exact_pattern(self, term: str) -> str:
        escaped = regex.escape(term)
        prefix = r"(?<![\p{L}\p{N}_])" if term and _TOKEN_BOUNDARY_PATTERN.fullmatch(term[0]) else ""
        suffix = r"(?![\p{L}\p{N}_])" if term and _TOKEN_BOUNDARY_PATTERN.fullmatch(term[-1]) else ""
        return f"{prefix}{escaped}{suffix}"

    def _select_non_overlapping(
        self,
        scored_matches: Sequence[_ScoredMatch],
        occupied_spans: Sequence[tuple[int, int]],
    ) -> list[Any]:
        selected: list[_ScoredMatch] = []
        for candidate in sorted(
            scored_matches,
            key=lambda item: (item.start, -(item.end - item.start), -item.priority, item.end),
        ):
            if self._overlaps_any(candidate.start, candidate.end, occupied_spans):
                continue
            if any(self._ranges_overlap(candidate.start, candidate.end, item.start, item.end) for item in selected):
                continue
            selected.append(candidate)
        return [item.value for item in sorted(selected, key=lambda item: (item.start, item.end))]

    def _warnings(
        self,
        segment: Segment,
        terminology_matches: Sequence[MatchedTerminologyEntry],
        protected_matches: Sequence[ProtectedStringMatch],
    ) -> list[str]:
        warnings = list(segment.warnings)
        highlight_colors = segment.metadata.get("highlight_colors") or []
        if highlight_colors:
            warnings.append(
                "Highlighted source text is present; highlight color semantics are not modeled automatically and should be manually checked."
            )
        if segment.requires_review:
            warnings.append("Segment was flagged earlier for manual review.")
        return list(dict.fromkeys(warnings))

    def _instructions(
        self,
        *,
        segment: Segment,
        resources: TerminologyResources,
        protected_matches: Sequence[ProtectedStringMatch],
        terminology_matches: Sequence[MatchedTerminologyEntry],
        source_language: str,
        target_language: str,
    ) -> list[str]:
        instructions = [
            f"Translate from {source_language} to {target_language}.",
            "Preserve all placeholders exactly as written, including inline boundary tokens.",
            "Prefer established railway terminology over literal translation.",
        ]
        if protected_matches:
            instructions.append("Keep all matched protected strings, identifiers, codes, and immutable abbreviations unchanged.")
        if terminology_matches:
            instructions.append("Use matched terminology targets where context fits and avoid any listed forbidden alternatives.")
        if any(match.metadata.get("entry_type") == "abbreviation_mapping" for match in terminology_matches):
            instructions.append("Replace the matched Czech document-specific abbreviations with the mapped Bulgarian abbreviations.")
        if any(not abbreviation.preserve_source and abbreviation.target_term for abbreviation in resources.abbreviations):
            instructions.append(
                "When document-specific Czech shorthands have supplied Bulgarian equivalents, replace them with the mapped Bulgarian shorthand rather than keeping the Czech form."
            )
        if segment.tokens and any(
            token.kind in {
                TokenKind.FIELD_BEGIN,
                TokenKind.FIELD_SEPARATOR,
                TokenKind.FIELD_END,
                TokenKind.HYPERLINK_START,
                TokenKind.HYPERLINK_END,
                TokenKind.BOOKMARK_START,
                TokenKind.BOOKMARK_END,
            }
            for token in segment.tokens
        ):
            instructions.append(
                "Visible text between FIELD, HYPERLINK, and BOOKMARK boundary placeholders is translatable; preserve only the placeholders themselves exactly."
            )
        if resources.translation_notes:
            instructions.append("Apply the supplied global project translation conventions in addition to segment-specific terminology.")
        highlight_colors = segment.metadata.get("highlight_colors") or []
        if highlight_colors:
            instructions.append(
                f"Source text includes highlighted content ({', '.join(str(color) for color in highlight_colors)}); preserve the intended semantic distinction and route for manual review if uncertain."
            )
        if segment.requires_review:
            instructions.append("This segment was flagged for manual review; do not normalize aggressively.")
        if not segment.is_translatable:
            instructions.append("This segment may not require translation beyond preserving placeholders and protected strings.")
        return list(dict.fromkeys(instructions))

    def _chapter_section_hint(
        self,
        segments: Sequence[Segment],
        index: int,
    ) -> str | None:
        current = segments[index]
        for previous in reversed(segments[:index]):
            if previous.part_name != current.part_name:
                continue
            if not self._is_heading_candidate(previous):
                continue
            return previous.plain_source_text or previous.source_text
        return None

    def _is_heading_candidate(self, segment: Segment) -> bool:
        text = (segment.plain_source_text or segment.source_text).strip()
        if not text:
            return False
        if segment.metadata.get("block_parent_kind") != "paragraph":
            return False
        if segment.tokens:
            return False
        if segment.requires_review:
            return False
        if any(text.endswith(mark) for mark in (".", "?", "!", ";")):
            return False
        if len(text.split()) > 10:
            return False
        if "\n" in text or "\t" in text:
            return False
        return bool(_HEADING_TEXT_PATTERN.fullmatch(text))

    def _compact_context(self, text: str | None, *, max_chars: int) -> str | None:
        if text is None:
            return None
        compact = regex.sub(r"\s+", " ", text).strip()
        if not compact:
            return None
        if len(compact) <= max_chars:
            return compact
        return compact[: max_chars - 1].rstrip() + "…"

    def _overlaps_any(self, start: int, end: int, spans: Sequence[tuple[int, int]]) -> bool:
        return any(self._ranges_overlap(start, end, other_start, other_end) for other_start, other_end in spans)

    def _ranges_overlap(self, start_a: int, end_a: int, start_b: int, end_b: int) -> bool:
        return not (end_a <= start_b or end_b <= start_a)


__all__ = ["BuiltContextPackages", "ContextBuilderService"]
