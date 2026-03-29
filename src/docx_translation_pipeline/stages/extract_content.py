from __future__ import annotations

from ..core.enums import StageName
from ..exceptions import PipelineError
from ..models import ArtifactRef, ExtractionArtifact, PackageLoadArtifact, PackagePart, PartDiscoveryArtifact
from ..package import LoadedDocxPackage, PackageLoader, PartDiscoveryService
from ..storage import document_directory, read_jsonl, stage_directory, write_json, write_jsonl
from ..text import CandidateNodeExtractor
from .base import BaseStage, StageContext


class ExtractContentStage(BaseStage):
    name = StageName.EXTRACT_CONTENT
    dependencies = (StageName.LOAD_PACKAGE, StageName.DISCOVER_PARTS)
    description = "Extract candidate visible OOXML text nodes from supported parts."

    def run(self, context: StageContext) -> ExtractionArtifact:
        load_artifact = context.dependencies.get(StageName.LOAD_PACKAGE)
        discovery_artifact = context.dependencies.get(StageName.DISCOVER_PARTS)

        source_docx = context.config.paths.source_docx
        if isinstance(load_artifact, PackageLoadArtifact) and load_artifact.package_snapshot is not None:
            source_docx = load_artifact.package_snapshot.path

        loader = PackageLoader()
        package = loader.open(source_docx)
        context.run_manifest.doc_id = package.doc_id

        parts = self._resolve_parts(package, discovery_artifact)
        extraction = CandidateNodeExtractor().extract(package=package, parts=parts)

        document_dir = document_directory(context.working_dir, package.doc_id)
        artifact_dir = stage_directory(document_dir, 3, self.name)
        artifact_dir.mkdir(parents=True, exist_ok=True)

        nodes_path = artifact_dir / "candidate_nodes.jsonl"
        summary_path = artifact_dir / "summary.json"
        write_jsonl(nodes_path, extraction.items)
        write_json(summary_path, extraction.summary)

        nodes_ref = ArtifactRef(
            path=nodes_path,
            media_type="application/jsonl",
            description="Candidate visible OOXML text nodes extracted prior to logical segmentation.",
            record_count=extraction.summary.item_count,
        )
        summary_ref = ArtifactRef(
            path=summary_path,
            media_type="application/json",
            description="Extraction summary and skip counters for candidate OOXML text nodes.",
        )
        return ExtractionArtifact(
            doc_id=package.doc_id,
            artifact_dir=artifact_dir,
            item_count=extraction.summary.item_count,
            translatable_count=extraction.summary.translatable_count,
            protected_count=extraction.summary.protected_count,
            ambiguous_count=extraction.summary.ambiguous_count,
            nodes=nodes_ref,
            summary=summary_ref,
            files=[nodes_ref, summary_ref],
            metadata={
                "supported_part_count": extraction.summary.supported_part_count,
                "extracted_part_count": extraction.summary.extracted_part_count,
                "support_counts_by_level": extraction.summary.support_counts_by_level,
                "support_reason_counts": extraction.summary.support_reason_counts,
                "skipped_support_reason_counts": extraction.summary.skipped_support_reason_counts,
            },
        )

    def _resolve_parts(
        self,
        package: LoadedDocxPackage,
        discovery_artifact: object | None,
    ) -> list[PackagePart]:
        if isinstance(discovery_artifact, PartDiscoveryArtifact) and discovery_artifact.parts_manifest is not None:
            try:
                parts: list[PackagePart] = []
                for record in read_jsonl(discovery_artifact.parts_manifest.path):
                    part = PackagePart.model_validate(record)
                    if part.is_relevant_text_part:
                        parts.append(part)
                return parts
            except FileNotFoundError as exc:
                raise PipelineError(
                    f"Part discovery manifest not found: {discovery_artifact.parts_manifest.path}"
                ) from exc

        return PartDiscoveryService().relevant_parts(package)
