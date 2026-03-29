from __future__ import annotations

from ..core.enums import StageName
from ..exceptions import PipelineError
from ..models import ArtifactRef, ContextArtifact, Segment, SegmentationArtifact
from ..storage import document_directory, read_jsonl, stage_directory, write_json, write_jsonl
from ..text import ContextBuilderService, TerminologyResourceLoader
from .base import BaseStage, StageContext


class BuildContextStage(BaseStage):
    name = StageName.BUILD_CONTEXT
    dependencies = (StageName.EXTRACT_CONTENT, StageName.SEGMENT_PROTECT)
    description = "Build translation-ready context packages and terminology guidance."

    def run(self, context: StageContext) -> ContextArtifact:
        segmentation_artifact = context.dependencies.get(StageName.SEGMENT_PROTECT)
        if not isinstance(segmentation_artifact, SegmentationArtifact) or segmentation_artifact.segments is None:
            raise PipelineError("Segmentation artifact is required before context building can run.")

        try:
            segments = [Segment.model_validate(record) for record in read_jsonl(segmentation_artifact.segments.path)]
        except FileNotFoundError as exc:
            raise PipelineError(f"Segmentation artifact file not found: {segmentation_artifact.segments.path}") from exc

        doc_id = segmentation_artifact.doc_id or context.run_manifest.doc_id
        if doc_id is None:
            raise PipelineError("Context building requires a resolved document identifier.")
        context.run_manifest.doc_id = doc_id

        resources = TerminologyResourceLoader().load(
            glossary_files=context.config.terminology.all_glossary_files(),
            protected_pattern_files=context.config.protection.all_pattern_files(),
            protected_term_files=context.config.protection.all_protected_term_files(),
            abbreviation_files=context.config.terminology.all_abbreviation_files(),
            translation_note_files=context.config.terminology.all_translation_note_files(),
        )
        built_contexts = ContextBuilderService().build(
            segments=segments,
            resources=resources,
            source_language=context.config.project.source_language,
            target_language=context.config.project.target_language,
        )

        document_dir = document_directory(context.working_dir, doc_id)
        artifact_dir = stage_directory(document_dir, 5, self.name)
        artifact_dir.mkdir(parents=True, exist_ok=True)

        contexts_path = artifact_dir / "contexts.jsonl"
        summary_path = artifact_dir / "summary.json"
        resources_path = artifact_dir / "resources.json"

        write_jsonl(contexts_path, built_contexts.items)
        write_json(summary_path, built_contexts.summary)
        write_json(resources_path, built_contexts.resources)

        contexts_ref = ArtifactRef(
            path=contexts_path,
            media_type="application/jsonl",
            description="Translation-ready context packages per logical segment.",
            record_count=built_contexts.summary.context_count,
        )
        summary_ref = ArtifactRef(
            path=summary_path,
            media_type="application/json",
            description="Context-building summary with terminology and risk counts.",
        )
        resources_ref = ArtifactRef(
            path=resources_path,
            media_type="application/json",
            description="Normalized terminology, protected-term, and abbreviation resources used for context building.",
        )

        return ContextArtifact(
            doc_id=doc_id,
            artifact_dir=artifact_dir,
            context_count=built_contexts.summary.context_count,
            contexts=contexts_ref,
            summary=summary_ref,
            resources=resources_ref,
            files=[contexts_ref, summary_ref, resources_ref],
            metadata={
                "matched_terminology_count": built_contexts.summary.matched_terminology_count,
                "matched_protected_count": built_contexts.summary.matched_protected_count,
                "risky_segment_count": built_contexts.summary.risky_segment_count,
                "loaded_terminology_count": built_contexts.summary.loaded_terminology_count,
                "loaded_protected_term_count": built_contexts.summary.loaded_protected_term_count,
                "loaded_abbreviation_count": built_contexts.summary.loaded_abbreviation_count,
                "loaded_translation_note_count": len(built_contexts.resources.translation_notes),
            },
        )
