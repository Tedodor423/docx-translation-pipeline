from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Any, Iterable, Sequence

import regex

from ..exceptions import PipelineError
from ..models import (
    AbbreviationEntry,
    AnnotationGlossaryEntry,
    ProtectedTermEntry,
    TerminologyEntry,
    TerminologyResources,
)
from ..storage import stable_identifier

LOGGER = logging.getLogger(__name__)

BUILTIN_SOURCE = "<built-in>"

DEFAULT_PROTECTED_PATTERNS: tuple[dict[str, object], ...] = (
    {
        "source_term": "project_designation",
        "pattern": r"(?<![\p{L}\p{N}_])(?:HV|VV)\d+\.\d+(?![\p{L}\p{N}_])",
        "preserve_reason": "Project car designations must remain unchanged.",
        "notes": "Built-in conservative project designation pattern.",
    },
    {
        "source_term": "device_code",
        "pattern": r"(?<![\p{L}\p{N}_])-[A-Z]\d{1,4}(?:\.\d+)?(?![\p{L}\p{N}_])",
        "preserve_reason": "Device and item codes must remain unchanged.",
        "notes": "Built-in conservative device/item code pattern.",
    },
    {
        "source_term": "screen_label",
        "pattern": r"(?<![\p{L}\p{N}_])P\d{3,}(?![\p{L}\p{N}_])",
        "preserve_reason": "Screen labels must remain unchanged.",
        "notes": "Built-in conservative screen label pattern.",
    },
)

DEFAULT_IMMUTABLE_ABBREVIATIONS: tuple[str, ...] = (
    "AC",
    "DC",
    "Wi-Fi",
    "CAN",
    "ADD",
    "ETCS",
    "GPS",
    "HVAC",
)

_ANNOTATION_ABBREVIATIONS_HEADER = "ИЗПОЛЗВАНИ СЪКРАЩЕНИЯ"
_ANNOTATION_TERMINOLOGY_HEADER = "ТЕРМИНОЛОГИЯ"
_UPPERCASE_ABBREVIATION_PATTERN = regex.compile(r"^\p{Lu}{1,10}$")
_PAREN_CONTENT_PATTERN = regex.compile(r"\(([^()]+)\)")


def _parse_bool(value: object, *, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "y"}:
        return True
    if normalized in {"0", "false", "no", "n"}:
        return False
    return default


def _split_multi_value(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]

    text = str(value).strip()
    if not text:
        return []
    if "|" in text:
        parts = text.split("|")
    elif ";" in text:
        parts = text.split(";")
    else:
        parts = [text]
    return [part.strip() for part in parts if part.strip()]


def _row_value(row: dict[str, object], *keys: str) -> str | None:
    for key in keys:
        value = row.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _looks_like_regex(pattern: str) -> bool:
    return bool(regex.search(r"(\\[AbBdDsSwWZ]|[.^$*+?{}\[\]|()])", pattern))


def _table_delimiter(path: Path) -> str:
    if path.suffix.lower() == ".tsv":
        return "\t"
    return ","


def _normalize_concept_text(text: str | None) -> str:
    if text is None:
        return ""
    normalized = text
    normalized = _PAREN_CONTENT_PATTERN.sub(" ", normalized)
    normalized = regex.sub(r"[&/,+\-–—:;]+", " ", normalized)
    normalized = regex.sub(r"[^\p{L}\p{N}\s]", " ", normalized)
    normalized = regex.sub(r"\s+", " ", normalized).strip().casefold()
    return normalized


def _extract_abbreviation_candidates(text: str | None) -> list[str]:
    if text is None:
        return []
    candidates: list[str] = []

    for group in _PAREN_CONTENT_PATTERN.findall(text):
        for part in regex.split(r"\s*/\s*", group):
            candidate = part.strip()
            if _UPPERCASE_ABBREVIATION_PATTERN.fullmatch(candidate):
                candidates.append(candidate)

    stripped = text.strip()
    if _UPPERCASE_ABBREVIATION_PATTERN.fullmatch(stripped):
        candidates.append(stripped)

    return list(dict.fromkeys(candidates))


def _split_annotation_meanings(text: str) -> list[str]:
    pieces = [piece.strip() for piece in regex.split(r"\s*/\s*|,\s*", text) if piece.strip()]
    return [piece for piece in pieces if len(piece) >= 3]


def _read_table(path: Path) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=_table_delimiter(path))
            return [dict(row) for row in reader]
    except FileNotFoundError as exc:
        raise PipelineError(f"Terminology resource file not found: {path}") from exc
    except OSError as exc:
        raise PipelineError(f"Could not read terminology resource file: {path}") from exc


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PipelineError(f"Terminology resource file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise PipelineError(f"Terminology resource file is not valid JSON: {path}") from exc
    except OSError as exc:
        raise PipelineError(f"Could not read terminology resource file: {path}") from exc


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise PipelineError(f"Terminology resource file not found: {path}") from exc
    except OSError as exc:
        raise PipelineError(f"Could not read terminology resource file: {path}") from exc


class TerminologyResourceLoader:
    """Load glossary, protected-term, and abbreviation resources in audit-friendly form."""

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._logger = logger or LOGGER

    def load(
        self,
        *,
        glossary_files: Sequence[Path] = (),
        protected_pattern_files: Sequence[Path] = (),
        protected_term_files: Sequence[Path] = (),
        abbreviation_files: Sequence[Path] = (),
        translation_note_files: Sequence[Path] = (),
    ) -> TerminologyResources:
        terminology_entries = list(self._builtin_terminology_entries())
        protected_terms = list(self._builtin_protected_terms())
        abbreviations = list(self._builtin_abbreviations())
        annotation_glossary: list[AnnotationGlossaryEntry] = []
        translation_notes: list[str] = []
        notes: list[str] = [
            "Terminology matching uses conservative longest non-overlapping phrase matches.",
            "Built-in protected defaults cover project designations, device/item codes, screen labels, and immutable international abbreviations.",
        ]

        for path in glossary_files:
            terminology_entries.extend(self.load_glossary_file(path))
        for path in protected_pattern_files:
            entries, entry_notes = self.load_protected_file(path)
            protected_terms.extend(entries)
            notes.extend(entry_notes)
        for path in protected_term_files:
            entries, entry_notes = self.load_protected_file(path)
            protected_terms.extend(entries)
            notes.extend(entry_notes)
        for path in abbreviation_files:
            abbreviations.extend(self.load_abbreviation_file(path))
        for path in translation_note_files:
            translation_notes.extend(self.load_translation_notes_file(path))
            annotation_glossary.extend(self.load_annotation_glossary_file(path))
        abbreviations.extend(
            self.derive_abbreviation_mappings(
                glossary_files=glossary_files,
                translation_note_files=translation_note_files,
            )
        )

        resources = TerminologyResources(
            terminology_entries=self._dedupe_terminology(terminology_entries),
            protected_terms=self._dedupe_protected_terms(protected_terms),
            abbreviations=self._dedupe_abbreviations(abbreviations),
            annotation_glossary=self._dedupe_annotation_glossary(annotation_glossary),
            notes=list(dict.fromkeys(notes)),
            translation_notes=list(dict.fromkeys(translation_notes)),
        )
        self._logger.info(
            "Loaded %d terminology entrie(s), %d protected-term entrie(s), %d abbreviation entrie(s), and %d translation-note document(s).",
            len(resources.terminology_entries),
            len(resources.protected_terms),
            len(resources.abbreviations),
            len(resources.translation_notes),
        )
        return resources

    def derive_abbreviation_mappings(
        self,
        *,
        glossary_files: Sequence[Path] = (),
        translation_note_files: Sequence[Path] = (),
    ) -> list[AbbreviationEntry]:
        annotation_lookup: dict[str, str] = {}
        for path in translation_note_files:
            annotation_lookup.update(self._annotation_abbreviation_lookup(path))

        if not annotation_lookup:
            return []

        entries: list[AbbreviationEntry] = []
        for path in glossary_files:
            suffix = path.suffix.lower()
            if suffix not in {".csv", ".tsv"}:
                continue
            for index, row in enumerate(_read_table(path), start=1):
                source_term = _row_value(row, "source", "source_term", "Termín ČJ", "Čeština")
                if source_term is None:
                    continue

                source_abbreviations = _extract_abbreviation_candidates(source_term)
                if not source_abbreviations:
                    continue

                target_term = _row_value(row, "target", "target_term", "Termín BG", "Bulharština")
                english_info = _row_value(row, "english", "english_term", "Termín AJ (pouze pro info)")

                target_abbreviations = _extract_abbreviation_candidates(target_term)
                derived_target = target_abbreviations[0] if target_abbreviations else None
                if derived_target is None:
                    candidate_keys = [
                        _normalize_concept_text(target_term),
                        _normalize_concept_text(english_info),
                        _normalize_concept_text(source_term),
                    ]
                    for key in candidate_keys:
                        if not key:
                            continue
                        derived_target = annotation_lookup.get(key)
                        if derived_target:
                            break

                if not derived_target:
                    continue

                for source_abbreviation in source_abbreviations:
                    if source_abbreviation in DEFAULT_IMMUTABLE_ABBREVIATIONS:
                        continue
                    if source_abbreviation == derived_target:
                        continue
                    entries.append(
                        AbbreviationEntry(
                            entry_id=stable_identifier(
                                "derived-abbreviation",
                                str(path.resolve()),
                                source_abbreviation,
                                derived_target,
                                str(index),
                            ),
                            source_term=source_abbreviation,
                            target_term=derived_target,
                            preserve_source=False,
                            notes="Derived from glossary rows plus annotation-based Bulgarian shorthand guidance.",
                            case_sensitive=True,
                            source_file=str(path.resolve()),
                            metadata={
                                "resource_type": "derived_abbreviation_mapping",
                                "derived_from": "glossary+annotation",
                                "glossary_row": index,
                            },
                        )
                    )

        if entries:
            self._logger.info("Derived %d document-specific abbreviation mapping(s) from glossary and annotation resources.", len(entries))
        return entries

    def load_glossary_file(self, path: Path) -> list[TerminologyEntry]:
        suffix = path.suffix.lower()
        if suffix == ".json":
            return self._load_glossary_json(path)
        if suffix in {".csv", ".tsv"}:
            return self._load_glossary_rows(path, _read_table(path))
        raise PipelineError(f"Unsupported glossary format for {path}. Expected .json, .csv, or .tsv.")

    def load_protected_file(self, path: Path) -> tuple[list[ProtectedTermEntry], list[str]]:
        suffix = path.suffix.lower()
        if suffix == ".json":
            return self._load_protected_json(path)
        if suffix in {".csv", ".tsv"}:
            return self._load_protected_rows(path, _read_table(path))
        raise PipelineError(f"Unsupported protected-term format for {path}. Expected .json, .csv, or .tsv.")

    def load_abbreviation_file(self, path: Path) -> list[AbbreviationEntry]:
        suffix = path.suffix.lower()
        if suffix == ".json":
            return self._load_abbreviation_json(path)
        if suffix in {".csv", ".tsv"}:
            return self._load_abbreviation_rows(path, _read_table(path))
        raise PipelineError(f"Unsupported abbreviation format for {path}. Expected .json, .csv, or .tsv.")

    def load_translation_notes_file(self, path: Path) -> list[str]:
        raw_text = _read_text(path)
        lines = [regex.sub(r"\s+", " ", line).strip() for line in raw_text.splitlines()]
        lines = [line for line in lines if line]
        if not lines:
            return []
        return [
            f"Project translation conventions from {path.name}:\n"
            + "\n".join(lines)
        ]

    def load_annotation_glossary_file(self, path: Path) -> list[AnnotationGlossaryEntry]:
        if path.suffix.lower() not in {".txt", ".md"}:
            return []

        raw_text = _read_text(path)
        if _ANNOTATION_ABBREVIATIONS_HEADER not in raw_text and _ANNOTATION_TERMINOLOGY_HEADER not in raw_text:
            return []

        entries: list[AnnotationGlossaryEntry] = []
        section: str | None = None
        for index, raw_line in enumerate(raw_text.splitlines(), start=1):
            line = raw_line.strip()
            if not line:
                continue
            if line == _ANNOTATION_ABBREVIATIONS_HEADER:
                section = "abbreviations"
                continue
            if line == _ANNOTATION_TERMINOLOGY_HEADER:
                section = "terminology"
                continue

            if "\t" not in line:
                continue

            if section == "abbreviations":
                if line.startswith("Съкращение") or line.startswith("Списък на използваните съкращения") or line.startswith("Table "):
                    continue
                abbreviation_text, meaning_text = [part.strip() for part in line.split("\t", 1)]
                abbreviation_candidates = _extract_abbreviation_candidates(abbreviation_text)
                if not abbreviation_candidates:
                    continue
                entries.append(
                    AnnotationGlossaryEntry(
                        entry_id=stable_identifier("annotation-glossary", str(path.resolve()), abbreviation_candidates[0], str(index)),
                        abbreviation=abbreviation_candidates[0],
                        meaning=meaning_text,
                        source_file=str(path.resolve()),
                        metadata={"section": section, "line_number": index},
                    )
                )
                continue

            if section == "terminology":
                if line.startswith("Терминология") or line.startswith("Термин\tОписание"):
                    continue
                term_text, description_text = [part.strip() for part in line.split("\t", 1)]
                abbreviation_candidates = _extract_abbreviation_candidates(term_text)
                if not abbreviation_candidates:
                    continue
                entries.append(
                    AnnotationGlossaryEntry(
                        entry_id=stable_identifier("annotation-glossary", str(path.resolve()), abbreviation_candidates[0], str(index)),
                        abbreviation=abbreviation_candidates[0],
                        meaning=description_text or term_text,
                        source_file=str(path.resolve()),
                        metadata={"section": section, "line_number": index, "term_text": term_text},
                    )
                )
        return entries

    def _annotation_abbreviation_lookup(self, path: Path) -> dict[str, str]:
        if path.suffix.lower() not in {".txt", ".md"}:
            return {}

        raw_text = _read_text(path)
        if _ANNOTATION_ABBREVIATIONS_HEADER not in raw_text and _ANNOTATION_TERMINOLOGY_HEADER not in raw_text:
            return {}

        lookup: dict[str, str] = {}
        section: str | None = None
        for raw_line in raw_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line == _ANNOTATION_ABBREVIATIONS_HEADER:
                section = "abbreviations"
                continue
            if line == _ANNOTATION_TERMINOLOGY_HEADER:
                section = "terminology"
                continue

            if section == "abbreviations":
                if line.startswith("Съкращение") or line.startswith("Списък на използваните съкращения") or line.startswith("Table "):
                    continue
                if "\t" not in line:
                    continue
                abbreviation_text, meaning_text = [part.strip() for part in line.split("\t", 1)]
                abbreviation_candidates = _extract_abbreviation_candidates(abbreviation_text)
                if not abbreviation_candidates:
                    continue
                target_abbreviation = abbreviation_candidates[0]
                for concept_piece in _split_annotation_meanings(meaning_text):
                    normalized = _normalize_concept_text(concept_piece)
                    if normalized:
                        lookup[normalized] = target_abbreviation
                continue

            if section == "terminology":
                if line.startswith("Терминология") or line.startswith("Термин\tОписание"):
                    continue
                if "\t" not in line:
                    continue
                term_text, _description = [part.strip() for part in line.split("\t", 1)]
                abbreviation_candidates = _extract_abbreviation_candidates(term_text)
                if not abbreviation_candidates:
                    continue
                target_abbreviation = abbreviation_candidates[0]
                for concept_piece in _split_annotation_meanings(term_text):
                    normalized = _normalize_concept_text(concept_piece)
                    if normalized:
                        lookup[normalized] = target_abbreviation

        return lookup

    def _builtin_terminology_entries(self) -> list[TerminologyEntry]:
        return []

    def _builtin_protected_terms(self) -> list[ProtectedTermEntry]:
        entries: list[ProtectedTermEntry] = []
        for index, item in enumerate(DEFAULT_PROTECTED_PATTERNS, start=1):
            entries.append(
                ProtectedTermEntry(
                    entry_id=stable_identifier("builtin-protected", str(index), str(item["pattern"])),
                    source_term=str(item["source_term"]),
                    preserve_reason=str(item["preserve_reason"]),
                    notes=str(item["notes"]),
                    case_sensitive=True,
                    match_kind="regex",
                    pattern=str(item["pattern"]),
                    source_file=BUILTIN_SOURCE,
                    metadata={"resource_type": "builtin_protected_pattern"},
                )
            )
        return entries

    def _builtin_abbreviations(self) -> list[AbbreviationEntry]:
        entries: list[AbbreviationEntry] = []
        for abbreviation in DEFAULT_IMMUTABLE_ABBREVIATIONS:
            entries.append(
                AbbreviationEntry(
                    entry_id=stable_identifier("builtin-abbreviation", abbreviation),
                    source_term=abbreviation,
                    target_term=abbreviation,
                    preserve_source=True,
                    notes="Immutable international abbreviation.",
                    case_sensitive=True,
                    source_file=BUILTIN_SOURCE,
                    metadata={"resource_type": "builtin_immutable_abbreviation"},
                )
            )
        return entries

    def _load_glossary_json(self, path: Path) -> list[TerminologyEntry]:
        payload = _read_json(path)
        rows = payload.get("entries")
        if not isinstance(rows, list):
            raise PipelineError(f"Glossary JSON must contain an 'entries' list: {path}")
        return self._load_glossary_rows(path, [dict(row) for row in rows if isinstance(row, dict)])

    def _load_glossary_rows(self, path: Path, rows: Iterable[dict[str, object]]) -> list[TerminologyEntry]:
        entries: list[TerminologyEntry] = []
        for index, row in enumerate(rows, start=1):
            source_term = _row_value(row, "source", "source_term", "Termín ČJ", "Čeština")
            target_term = _row_value(row, "target", "target_term", "Termín BG", "Bulharština")
            if source_term is None:
                raise PipelineError(f"Glossary row {index} in {path} is missing source values.")
            if target_term is None:
                self._logger.warning(
                    "Skipping glossary row %d in %s because it has no target-language value.",
                    index,
                    path,
                )
                continue

            entries.append(
                TerminologyEntry(
                    entry_id=stable_identifier("glossary", str(path.resolve()), source_term, target_term, str(index)),
                    source_term=source_term,
                    target_term=target_term,
                    notes=_row_value(row, "notes", "note", "Poznámka"),
                    forbidden_alternatives=_split_multi_value(row.get("forbidden_alternatives")),
                    case_sensitive=_parse_bool(row.get("case_sensitive"), default=False),
                    source_file=str(path.resolve()),
                    metadata={"resource_type": "glossary"},
                )
            )
        return entries

    def _load_protected_json(self, path: Path) -> tuple[list[ProtectedTermEntry], list[str]]:
        payload = _read_json(path)
        notes: list[str] = []
        rows: list[dict[str, object]]
        if isinstance(payload.get("patterns"), list):
            rows = [dict(row) for row in payload["patterns"] if isinstance(row, dict)]
        elif isinstance(payload.get("entries"), list):
            rows = [dict(row) for row in payload["entries"] if isinstance(row, dict)]
        else:
            raise PipelineError(f"Protected-term JSON must contain a 'patterns' or 'entries' list: {path}")
        return self._load_protected_rows(path, rows)

    def _load_protected_rows(
        self,
        path: Path,
        rows: Iterable[dict[str, object]],
    ) -> tuple[list[ProtectedTermEntry], list[str]]:
        entries: list[ProtectedTermEntry] = []
        notes: list[str] = []

        for index, row in enumerate(rows, start=1):
            term = _row_value(row, "term", "source", "source_term", "name")
            pattern = _row_value(row, "pattern")
            preserve_reason = _row_value(row, "preserve_reason", "reason", "notes", "note") or "Protected term."
            raw_kind = (_row_value(row, "match_kind", "kind") or "exact").lower()
            case_sensitive = _parse_bool(row.get("case_sensitive"), default=True)

            match_kind = "regex" if raw_kind == "regex" else "exact"
            if pattern and match_kind == "exact" and _looks_like_regex(pattern):
                match_kind = "regex"
                notes.append(
                    f"Protected resource {path.name} contains regex-like content marked as exact; it was interpreted as regex conservatively."
                )

            if match_kind == "regex":
                effective_pattern = pattern or term
                if not effective_pattern:
                    raise PipelineError(f"Protected row {index} in {path} is missing a regex pattern.")
                entries.append(
                    ProtectedTermEntry(
                        entry_id=stable_identifier(
                            "protected",
                            str(path.resolve()),
                            effective_pattern,
                            str(index),
                        ),
                        source_term=term or effective_pattern,
                        preserve_reason=preserve_reason,
                        notes=_row_value(row, "notes", "note"),
                        case_sensitive=case_sensitive,
                        match_kind="regex",
                        pattern=effective_pattern,
                        source_file=str(path.resolve()),
                        metadata={"resource_type": "protected"},
                    )
                )
                continue

            effective_term = term or pattern
            if not effective_term:
                raise PipelineError(f"Protected row {index} in {path} is missing a term value.")
            entries.append(
                ProtectedTermEntry(
                    entry_id=stable_identifier("protected", str(path.resolve()), effective_term, str(index)),
                    source_term=effective_term,
                    preserve_reason=preserve_reason,
                    notes=_row_value(row, "notes", "note"),
                    case_sensitive=case_sensitive,
                    match_kind="exact",
                    source_file=str(path.resolve()),
                    metadata={"resource_type": "protected"},
                )
            )
        return entries, notes

    def _load_abbreviation_json(self, path: Path) -> list[AbbreviationEntry]:
        payload = _read_json(path)
        rows = payload.get("entries")
        if not isinstance(rows, list):
            raise PipelineError(f"Abbreviation JSON must contain an 'entries' list: {path}")
        return self._load_abbreviation_rows(path, [dict(row) for row in rows if isinstance(row, dict)])

    def _load_abbreviation_rows(self, path: Path, rows: Iterable[dict[str, object]]) -> list[AbbreviationEntry]:
        entries: list[AbbreviationEntry] = []
        for index, row in enumerate(rows, start=1):
            source_term = _row_value(row, "source", "source_term", "abbreviation")
            if source_term is None:
                raise PipelineError(f"Abbreviation row {index} in {path} is missing a source abbreviation.")

            target_term = _row_value(row, "target", "target_term")
            preserve_source = _parse_bool(row.get("preserve"), default=target_term is None or target_term == source_term)
            entries.append(
                AbbreviationEntry(
                    entry_id=stable_identifier("abbreviation", str(path.resolve()), source_term, str(index)),
                    source_term=source_term,
                    target_term=target_term if not preserve_source else (target_term or source_term),
                    preserve_source=preserve_source,
                    notes=_row_value(row, "notes", "note"),
                    case_sensitive=_parse_bool(row.get("case_sensitive"), default=True),
                    source_file=str(path.resolve()),
                    metadata={"resource_type": "abbreviation"},
                )
            )
        return entries

    def _dedupe_terminology(self, entries: Sequence[TerminologyEntry]) -> list[TerminologyEntry]:
        unique: dict[tuple[str, bool], TerminologyEntry] = {}
        for entry in entries:
            key = (
                entry.source_term if entry.case_sensitive else entry.source_term.casefold(),
                entry.case_sensitive,
            )
            unique[key] = entry
        return list(unique.values())

    def _dedupe_protected_terms(self, entries: Sequence[ProtectedTermEntry]) -> list[ProtectedTermEntry]:
        unique: dict[tuple[str, str, bool], ProtectedTermEntry] = {}
        for entry in entries:
            key_value = entry.pattern or entry.source_term
            key = (
                entry.match_kind,
                key_value if entry.case_sensitive else key_value.casefold(),
                entry.case_sensitive,
            )
            unique[key] = entry
        return list(unique.values())

    def _dedupe_abbreviations(self, entries: Sequence[AbbreviationEntry]) -> list[AbbreviationEntry]:
        unique: dict[tuple[str, bool], AbbreviationEntry] = {}
        for entry in entries:
            key = (
                entry.source_term if entry.case_sensitive else entry.source_term.casefold(),
                entry.case_sensitive,
            )
            unique[key] = entry
        return list(unique.values())

    def _dedupe_annotation_glossary(self, entries: Sequence[AnnotationGlossaryEntry]) -> list[AnnotationGlossaryEntry]:
        unique: dict[str, AnnotationGlossaryEntry] = {}
        for entry in entries:
            unique[entry.abbreviation.casefold()] = entry
        return list(unique.values())


__all__ = ["TerminologyResourceLoader", "DEFAULT_IMMUTABLE_ABBREVIATIONS", "DEFAULT_PROTECTED_PATTERNS"]
