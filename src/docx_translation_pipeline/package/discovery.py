from __future__ import annotations

import logging
from pathlib import Path

from ..models import ArtifactRef, PackagePart, PartDiscoveryArtifact
from ..storage import write_jsonl
from .loader import LoadedDocxPackage

LOGGER = logging.getLogger(__name__)


class PartDiscoveryService:
    """
    Filter and persist text-bearing OOXML part metadata.

    Current relevance detection is intentionally conservative:
    it guarantees the required core text-bearing parts and uses light heuristics
    based on relationship type and WordprocessingML root names to prepare for
    broader discovery later.
    """

    def __init__(self, *, logger: logging.Logger | None = None) -> None:
        self._logger = logger or LOGGER

    def list_parts(self, package: LoadedDocxPackage) -> list[PackagePart]:
        return package.list_parts()

    def relevant_parts(self, package: LoadedDocxPackage) -> list[PackagePart]:
        return package.relevant_text_parts()

    def discover(self, package: LoadedDocxPackage) -> list[PackagePart]:
        relevant_parts = self.relevant_parts(package)
        self._logger.info(
            "Identified %d relevant text-bearing OOXML part(s) out of %d package entries.",
            len(relevant_parts),
            package.entry_count,
        )
        return relevant_parts

    def build_discovery_artifact(
        self,
        package: LoadedDocxPackage,
        artifact_dir: Path,
    ) -> PartDiscoveryArtifact:
        artifact_dir = artifact_dir.resolve()
        artifact_dir.mkdir(parents=True, exist_ok=True)

        parts = self.list_parts(package)
        relevant_parts = self.relevant_parts(package)
        parts_manifest_path = artifact_dir / "parts.jsonl"

        self._logger.info("Writing part discovery manifest to %s", parts_manifest_path)
        write_jsonl(parts_manifest_path, parts)

        parts_manifest = ArtifactRef(
            path=parts_manifest_path,
            media_type="application/jsonl",
            description="Discovered OOXML package parts with relevance metadata.",
            record_count=len(parts),
        )

        return PartDiscoveryArtifact(
            doc_id=package.doc_id,
            artifact_dir=artifact_dir,
            part_count=len(parts),
            relevant_part_count=len(relevant_parts),
            parts_manifest=parts_manifest,
            files=[parts_manifest],
            metadata={
                "heuristic_note": (
                    "Relevant part detection currently guarantees the main document, "
                    "headers, footers, footnotes, endnotes, and comments. "
                    "Additional text-bearing parts are only candidates when relationship "
                    "or root-tag heuristics clearly suggest WordprocessingML text content."
                )
            },
        )
