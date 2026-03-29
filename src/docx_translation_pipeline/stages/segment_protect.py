from __future__ import annotations

from ..core.enums import StageName
from ..exceptions import PipelineError
from ..models import (
    ArtifactRef,
    CandidateTextNode,
    ExtractionArtifact,
    ExtractionSummary,
    PackageLoadArtifact,
    SegmentationArtifact,
)
from ..package import LoadedDocxPackage, PackageLoader, PartDiscoveryService
from ..storage import (
    document_directory,
    read_json,
    read_jsonl,
    stage_directory,
    write_json,
    write_jsonl,
)
from ..text import CandidateNodeExtractor, SegmentationService
from .base import BaseStage, StageContext


class SegmentProtectStage(BaseStage):
    name = StageName.SEGMENT_PROTECT
    dependencies = (StageName.LOAD_PACKAGE, StageName.EXTRACT_CONTENT)
    description = "Create deterministic logical segments and inline protected-token placeholders."

    def run(self, context: StageContext) -> SegmentationArtifact:
        load_artifact = context.dependencies.get(StageName.LOAD_PACKAGE)
        extraction_artifact = context.dependencies.get(StageName.EXTRACT_CONTENT)

        source_docx = context.config.paths.source_docx
        if isinstance(load_artifact, PackageLoadArtifact) and load_artifact.package_snapshot is not None:
            source_docx = load_artifact.package_snapshot.path

        package = PackageLoader().open(source_docx)
        context.run_manifest.doc_id = package.doc_id

        items, extraction_summary = self._resolve_extraction(package, extraction_artifact)
        segmentation = SegmentationService().segment(
            package=package,
            items=items,
            extraction_summary=extraction_summary,
        )

        document_dir = document_directory(context.working_dir, package.doc_id)
        artifact_dir = stage_directory(document_dir, 4, self.name)
        artifact_dir.mkdir(parents=True, exist_ok=True)

        segments_path = artifact_dir / "segments.jsonl"
        tokens_path = artifact_dir / "tokens.jsonl"
        summary_path = artifact_dir / "summary.json"

        write_jsonl(segments_path, segmentation.segments)
        write_jsonl(tokens_path, segmentation.tokens)
        write_json(summary_path, segmentation.summary)

        segments_ref = ArtifactRef(
            path=segments_path,
            media_type="application/jsonl",
            description="Logical paragraph-level translation segments with inline protected placeholders.",
            record_count=segmentation.summary.logical_segment_count,
        )
        tokens_ref = ArtifactRef(
            path=tokens_path,
            media_type="application/jsonl",
            description="Protected inline token registry for all logical segments in extraction order.",
            record_count=segmentation.summary.token_count,
        )
        summary_ref = ArtifactRef(
            path=summary_path,
            media_type="application/json",
            description="Segmentation report with token counts and review flags.",
        )
        return SegmentationArtifact(
            doc_id=package.doc_id,
            artifact_dir=artifact_dir,
            segment_count=segmentation.summary.logical_segment_count,
            token_count=segmentation.summary.token_count,
            review_segment_count=segmentation.summary.review_segment_count,
            segments=segments_ref,
            tokens=tokens_ref,
            summary=summary_ref,
            files=[segments_ref, tokens_ref, summary_ref],
            metadata={
                "extracted_node_count": segmentation.summary.extracted_node_count,
                "token_counts_by_type": segmentation.summary.token_counts_by_type,
                "review_segment_ids": segmentation.summary.review_segment_ids,
                "non_translatable_segment_count": segmentation.summary.non_translatable_segment_count,
                "support_counts_by_level": segmentation.summary.support_counts_by_level,
                "support_reason_counts": segmentation.summary.support_reason_counts,
            },
        )

    def _resolve_extraction(
        self,
        package: LoadedDocxPackage,
        extraction_artifact: object | None,
    ) -> tuple[list[CandidateTextNode], ExtractionSummary | None]:
        if isinstance(extraction_artifact, ExtractionArtifact) and extraction_artifact.nodes is not None:
            try:
                items = [
                    CandidateTextNode.model_validate(record)
                    for record in read_jsonl(extraction_artifact.nodes.path)
                ]
                summary = None
                if extraction_artifact.summary is not None:
                    summary = ExtractionSummary.model_validate(read_json(extraction_artifact.summary.path))
                return items, summary
            except FileNotFoundError as exc:
                raise PipelineError(
                    f"Extraction artifact file not found: {exc.filename}"
                ) from exc

        parts = PartDiscoveryService().relevant_parts(package)
        extraction = CandidateNodeExtractor().extract(package=package, parts=parts)
        return list(extraction.items), extraction.summary
