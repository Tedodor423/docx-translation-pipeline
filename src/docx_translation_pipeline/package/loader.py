from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from ..exceptions import PipelineError
from ..models import ArtifactRef, PackageLoadArtifact, PackagePart
from ..ooxml.paths import (
    classify_part_role,
    is_xml_part_name,
    minimum_text_bearing_reason,
    normalize_part_name,
    part_extension,
)
from ..ooxml.xml import parse_xml_bytes, split_tag
from ..storage import write_jsonl
from .relationships import PackageRelationship, parse_relationships

CONTENT_TYPES_NAMESPACE = "http://schemas.openxmlformats.org/package/2006/content-types"
CONTENT_TYPES_NS = {"ct": CONTENT_TYPES_NAMESPACE}

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ContentTypesIndex:
    defaults: dict[str, str]
    overrides: dict[str, str]

    def content_type_for(self, part_name: str) -> str | None:
        normalized = normalize_part_name(part_name)
        if normalized in self.overrides:
            return self.overrides[normalized]

        extension = part_extension(normalized).lstrip(".")
        if not extension:
            return None
        return self.defaults.get(extension)


@dataclass(slots=True)
class LoadedDocxPackage:
    source_path: Path
    source_sha256: str
    package_bytes: bytes
    package_size_bytes: int
    parts: tuple[PackagePart, ...]
    relationships: tuple[PackageRelationship, ...] = ()
    content_types: ContentTypesIndex | None = None
    _parts_by_name: dict[str, PackagePart] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._parts_by_name = {part.part_name: part for part in self.parts}

    @property
    def doc_id(self) -> str:
        return self.source_sha256

    @property
    def entry_count(self) -> int:
        return len(self.parts)

    def list_parts(self, *, xml_only: bool | None = None) -> list[PackagePart]:
        if xml_only is None:
            return list(self.parts)
        return [part for part in self.parts if part.is_xml is xml_only]

    def get_part(self, part_name: str) -> PackagePart:
        normalized = normalize_part_name(part_name)
        try:
            return self._parts_by_name[normalized]
        except KeyError as exc:
            raise PipelineError(f"Package part not found: {part_name}") from exc

    def relevant_text_parts(self) -> list[PackagePart]:
        return [part for part in self.parts if part.is_relevant_text_part]

    def read_part_bytes(self, part_name: str) -> bytes:
        normalized = normalize_part_name(part_name)
        with ZipFile(BytesIO(self.package_bytes), mode="r") as archive:
            try:
                return archive.read(normalized)
            except KeyError as exc:
                raise PipelineError(f"Package part not found in ZIP archive: {part_name}") from exc

    def read_xml_root(self, part_name: str):
        part = self.get_part(part_name)
        if not part.is_xml:
            raise PipelineError(f"Package part is not XML: {part_name}")
        try:
            return parse_xml_bytes(self.read_part_bytes(part_name))
        except PipelineError:
            raise
        except Exception as exc:
            raise PipelineError(f"Failed to parse XML for package part: {part_name}") from exc

    def read_xml_tree(self, part_name: str):
        return self.read_xml_root(part_name).getroottree()

    def inspect_summary(self) -> dict[str, object]:
        return {
            "source_path": str(self.source_path),
            "doc_id": self.doc_id,
            "entry_count": self.entry_count,
            "xml_part_count": len([part for part in self.parts if part.is_xml]),
            "relevant_text_part_count": len(self.relevant_text_parts()),
            "relationship_count": len(self.relationships),
        }


class PackageLoader:
    """Load a DOCX as an OOXML zip package and expose read-only inspection helpers."""

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._logger = logger or LOGGER

    def load(self, source_docx: Path) -> LoadedDocxPackage:
        return self.open(source_docx)

    def open(self, source_docx: Path) -> LoadedDocxPackage:
        source_path = source_docx.resolve()
        self._logger.info("Opening DOCX package: %s", source_path)

        if not source_path.exists():
            raise PipelineError(f"DOCX source file does not exist: {source_path}")
        if source_path.suffix.lower() != ".docx":
            raise PipelineError(f"Expected a .docx file, got: {source_path}")

        try:
            package_bytes = source_path.read_bytes()
        except OSError as exc:
            raise PipelineError(f"Could not read DOCX source file: {source_path}") from exc

        source_sha256 = hashlib.sha256(package_bytes).hexdigest()

        try:
            with ZipFile(BytesIO(package_bytes), mode="r") as archive:
                content_types = self._parse_content_types(archive)
                relationships = parse_relationships(package_bytes)
                relationship_index = self._relationship_index(relationships)
                parts = self._build_package_parts(archive, content_types, relationship_index)
        except BadZipFile as exc:
            raise PipelineError(f"File is not a valid DOCX/ZIP package: {source_path}") from exc

        self._logger.info(
            "Loaded DOCX package %s with %d entries and %d relevant text-bearing part(s).",
            source_path,
            len(parts),
            len([part for part in parts if part.is_relevant_text_part]),
        )

        return LoadedDocxPackage(
            source_path=source_path,
            source_sha256=source_sha256,
            package_bytes=package_bytes,
            package_size_bytes=len(package_bytes),
            parts=tuple(parts),
            relationships=relationships,
            content_types=content_types,
        )

    def build_load_artifact(self, package: LoadedDocxPackage, artifact_dir: Path) -> PackageLoadArtifact:
        artifact_dir = artifact_dir.resolve()
        artifact_dir.mkdir(parents=True, exist_ok=True)

        entries_manifest_path = artifact_dir / "entries.jsonl"
        package_snapshot_path = artifact_dir / "source_package.docx"

        self._logger.info("Writing package snapshot to %s", package_snapshot_path)
        package_snapshot_path.write_bytes(package.package_bytes)

        self._logger.info("Writing package entry manifest to %s", entries_manifest_path)
        write_jsonl(entries_manifest_path, package.parts)

        entries_manifest = ArtifactRef(
            path=entries_manifest_path,
            media_type="application/jsonl",
            description="Enumerated DOCX package entries with OOXML metadata.",
            record_count=package.entry_count,
        )
        package_snapshot = ArtifactRef(
            path=package_snapshot_path,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            description="Immutable package snapshot for later rewrite/repack stages.",
            sha256=package.source_sha256,
        )

        return PackageLoadArtifact(
            doc_id=package.doc_id,
            artifact_dir=artifact_dir,
            source_docx=package.source_path,
            source_docx_sha256=package.source_sha256,
            package_size_bytes=package.package_size_bytes,
            entry_count=package.entry_count,
            entries_manifest=entries_manifest,
            package_snapshot=package_snapshot,
            files=[entries_manifest, package_snapshot],
            metadata={
                "relationship_count": len(package.relationships),
                "xml_part_count": len([part for part in package.parts if part.is_xml]),
            },
        )

    def _parse_content_types(self, archive: ZipFile) -> ContentTypesIndex:
        try:
            content_types_bytes = archive.read("[Content_Types].xml")
        except KeyError as exc:
            raise PipelineError("DOCX package is missing [Content_Types].xml") from exc

        try:
            root = parse_xml_bytes(content_types_bytes)
        except PipelineError:
            raise
        except Exception as exc:
            raise PipelineError("Failed to parse [Content_Types].xml from DOCX package") from exc
        defaults: dict[str, str] = {}
        overrides: dict[str, str] = {}

        for default_element in root.xpath("./ct:Default", namespaces=CONTENT_TYPES_NS):
            extension = (default_element.get("Extension") or "").lower()
            content_type = default_element.get("ContentType")
            if extension and content_type:
                defaults[extension] = content_type

        for override_element in root.xpath("./ct:Override", namespaces=CONTENT_TYPES_NS):
            part_name = override_element.get("PartName")
            content_type = override_element.get("ContentType")
            if part_name and content_type:
                overrides[normalize_part_name(part_name)] = content_type

        return ContentTypesIndex(defaults=defaults, overrides=overrides)

    def _build_package_parts(
        self,
        archive: ZipFile,
        content_types: ContentTypesIndex,
        relationship_index: dict[str, dict[str, set[str]]],
    ) -> list[PackagePart]:
        parts: list[PackagePart] = []

        for entry_index, info in enumerate(archive.infolist(), start=1):
            normalized_part_name = normalize_part_name(info.filename)
            part_bytes = archive.read(info.filename)
            content_type = content_types.content_type_for(normalized_part_name)
            is_xml = self._is_xml_part(normalized_part_name, content_type)

            root_tag: str | None = None
            root_namespace: str | None = None
            root_local_name: str | None = None
            if is_xml:
                try:
                    root = parse_xml_bytes(part_bytes)
                except PipelineError:
                    raise
                except Exception as exc:
                    raise PipelineError(f"Failed to parse XML package part: {normalized_part_name}") from exc
                root_tag = str(root.tag)
                root_namespace, root_local_name = split_tag(root_tag)

            target_relationships = relationship_index.get(normalized_part_name, {})
            relationship_types = sorted(target_relationships.get("relationship_types", set()))
            relationship_source_parts = sorted(target_relationships.get("source_part_names", set()))
            relationship_type = relationship_types[0] if relationship_types else None

            role = classify_part_role(
                normalized_part_name,
                relationship_type=relationship_type,
                root_namespace=root_namespace,
                root_local_name=root_local_name,
            )
            discovery_reason = minimum_text_bearing_reason(
                normalized_part_name,
                relationship_type=relationship_type,
                root_namespace=root_namespace,
                root_local_name=root_local_name,
            )

            parts.append(
                PackagePart(
                    part_name=normalized_part_name,
                    normalized_part_name=normalized_part_name,
                    entry_index=entry_index,
                    extension=part_extension(normalized_part_name),
                    content_type=content_type,
                    relationship_type=relationship_type,
                    relationship_types=relationship_types,
                    relationship_source_parts=relationship_source_parts,
                    root_tag=root_tag,
                    root_namespace=root_namespace,
                    root_local_name=root_local_name,
                    is_xml=is_xml,
                    role=role,
                    size_bytes=info.file_size,
                    compressed_size_bytes=info.compress_size,
                    crc32=info.CRC,
                    sha256=hashlib.sha256(part_bytes).hexdigest(),
                    is_relevant_text_part=discovery_reason is not None,
                    discovery_reason=discovery_reason,
                )
            )

        return parts

    def _relationship_index(
        self,
        relationships: tuple[PackageRelationship, ...],
    ) -> dict[str, dict[str, set[str]]]:
        index: dict[str, dict[str, set[str]]] = {}
        for relationship in relationships:
            if relationship.target_part_name is None:
                continue
            bucket = index.setdefault(
                relationship.target_part_name,
                {"relationship_types": set(), "source_part_names": set()},
            )
            bucket["relationship_types"].add(relationship.relationship_type)
            if relationship.source_part_name:
                bucket["source_part_names"].add(relationship.source_part_name)
        return index

    def _is_xml_part(self, part_name: str, content_type: str | None) -> bool:
        if is_xml_part_name(part_name):
            return True
        if content_type is None:
            return False
        lowered = content_type.lower()
        return lowered.endswith("/xml") or lowered.endswith("+xml")
