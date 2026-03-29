from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZipFile

from ..exceptions import PipelineError
from ..ooxml.paths import normalize_part_name
from ..ooxml.xml import parse_xml_bytes

PACKAGE_RELATIONSHIPS_NAMESPACE = "http://schemas.openxmlformats.org/package/2006/relationships"
PACKAGE_RELATIONSHIPS_NS = {"pr": PACKAGE_RELATIONSHIPS_NAMESPACE}


@dataclass(frozen=True, slots=True)
class PackageRelationship:
    source_part_name: str
    relationship_id: str
    relationship_type: str
    target: str
    target_mode: str | None
    target_part_name: str | None


def relationship_part_name(part_name: str) -> str:
    source_path = PurePosixPath(part_name.lstrip("/"))
    return str(source_path.parent / "_rels" / f"{source_path.name}.rels")


def source_part_name_for_relationship_part(rels_part_name: str) -> str:
    normalized = normalize_part_name(rels_part_name)
    rels_path = PurePosixPath(normalized)
    if normalized == "_rels/.rels":
        return ""
    if rels_path.parent.name != "_rels":
        raise ValueError(f"Relationship part path is not valid: {rels_part_name}")
    source_parent = rels_path.parent.parent
    source_name = rels_path.name[:-5]
    return normalize_part_name(str(source_parent / source_name))


def normalize_relationship_target(source_part_name: str, target: str) -> str:
    target_path = PurePosixPath(target)
    if target_path.is_absolute():
        return normalize_part_name(str(target_path))

    if not source_part_name:
        return normalize_part_name(str(target_path))

    source_path = PurePosixPath(source_part_name.lstrip("/"))
    return normalize_part_name(str(source_path.parent / target_path))


def parse_relationships(package_bytes: bytes) -> tuple[PackageRelationship, ...]:
    relationships: list[PackageRelationship] = []

    with ZipFile(BytesIO(package_bytes), mode="r") as archive:
        for info in archive.infolist():
            if not info.filename.endswith(".rels"):
                continue

            rels_part_name = normalize_part_name(info.filename)
            try:
                root = parse_xml_bytes(archive.read(info.filename))
            except PipelineError:
                raise
            except Exception as exc:
                raise PipelineError(f"Failed to parse relationship part: {rels_part_name}") from exc
            source_part_name = source_part_name_for_relationship_part(rels_part_name)

            for relationship_element in root.xpath("./pr:Relationship", namespaces=PACKAGE_RELATIONSHIPS_NS):
                relationship_id = relationship_element.get("Id")
                relationship_type = relationship_element.get("Type")
                target = relationship_element.get("Target")
                target_mode = relationship_element.get("TargetMode")

                target_part_name: str | None = None
                if target and (target_mode or "").lower() != "external":
                    target_part_name = normalize_relationship_target(source_part_name, target)

                relationships.append(
                    PackageRelationship(
                        source_part_name=source_part_name,
                        relationship_id=relationship_id or "",
                        relationship_type=relationship_type or "",
                        target=target or "",
                        target_mode=target_mode,
                        target_part_name=target_part_name,
                    )
                )

    return tuple(relationships)
