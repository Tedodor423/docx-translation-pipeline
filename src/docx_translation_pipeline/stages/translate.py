from __future__ import annotations

from ..core.enums import StageName
from ..exceptions import PipelineError
from ..models import (
    ArtifactRef,
    ContextArtifact,
    ContextBuildSummary,
    PackageLoadArtifact,
    TerminologyResources,
    TranslationArtifact,
    TranslationContextBundle,
    TranslationContextPackage,
)
from ..package import PackageLoader, PartDiscoveryService
from ..providers import build_provider, build_translation_request_from_bundle
from ..storage import document_directory, read_json, read_jsonl, stage_directory, write_json, write_jsonl
from ..text import CandidateNodeExtractor, ContextBuilderService, SegmentationService, TerminologyResourceLoader
from .base import BaseStage, StageContext


class TranslateStage(BaseStage):
    name = StageName.TRANSLATE
    dependencies = (StageName.SEGMENT_PROTECT, StageName.BUILD_CONTEXT)
    description = "Translate logical segments through a pluggable provider abstraction with strict JSON validation."

    def run(self, context: StageContext) -> TranslationArtifact:
        doc_id, bundle = self._resolve_context_bundle(context)
        context.run_manifest.doc_id = doc_id
        request = build_translation_request_from_bundle(bundle, provider_config=context.config.provider)
        execution = build_provider(context.config.provider).translate(
            request,
            provider_config=context.config.provider,
        )

        document_dir = document_directory(context.working_dir, doc_id)
        artifact_dir = stage_directory(document_dir, 6, self.name)
        artifact_dir.mkdir(parents=True, exist_ok=True)

        request_path = artifact_dir / "request.json"
        prompts_path = artifact_dir / "prompts.jsonl"
        attempts_path = artifact_dir / "attempts.jsonl"
        result_path = artifact_dir / "result.json"
        summary_path = artifact_dir / "summary.json"

        write_json(request_path, execution.request)
        write_jsonl(prompts_path, execution.prompts)
        write_jsonl(attempts_path, execution.attempts)
        write_json(result_path, execution.result)
        write_json(summary_path, execution.result.summary)

        request_ref = ArtifactRef(
            path=request_path,
            media_type="application/json",
            description="Normalized translation request derived from context packages.",
            record_count=len(execution.request.items),
        )
        prompts_ref = ArtifactRef(
            path=prompts_path,
            media_type="application/jsonl",
            description="Deterministic prompt batches for provider execution or dry-run inspection.",
            record_count=len(execution.prompts),
        )
        attempts_ref = ArtifactRef(
            path=attempts_path,
            media_type="application/jsonl",
            description="Provider attempt log including retries, raw responses, and validation errors.",
            record_count=len(execution.attempts),
        )
        result_ref = ArtifactRef(
            path=result_path,
            media_type="application/json",
            description="Validated translation result payload with per-segment issues and review flags.",
            record_count=len(execution.result.items),
        )
        summary_ref = ArtifactRef(
            path=summary_path,
            media_type="application/json",
            description="Translation execution summary with retry and validation counts.",
        )

        result_summary = execution.result.summary
        return TranslationArtifact(
            doc_id=doc_id,
            artifact_dir=artifact_dir,
            segment_count=len(execution.result.items),
            batch_count=len(execution.prompts),
            prompt_count=len(execution.prompts),
            attempt_count=len(execution.attempts),
            review_segment_count=result_summary.needs_review_count if result_summary is not None else 0,
            dry_run=execution.result.dry_run,
            request=request_ref,
            prompts=prompts_ref,
            attempts=attempts_ref,
            result=result_ref,
            summary=summary_ref,
            files=[request_ref, prompts_ref, attempts_ref, result_ref, summary_ref],
            metadata={
                "translated_count": result_summary.translated_count if result_summary is not None else 0,
                "validation_failure_count": result_summary.validation_failure_count if result_summary is not None else 0,
                "retry_count": result_summary.retry_count if result_summary is not None else 0,
                "issue_counts_by_code": result_summary.issue_counts_by_code if result_summary is not None else {},
                "provider_kind": context.config.provider.kind.value,
                "model_name": context.config.provider.model_name,
            },
        )

    def _resolve_context_bundle(self, context: StageContext) -> tuple[str, TranslationContextBundle]:
        context_artifact = context.dependencies.get(StageName.BUILD_CONTEXT)
        if isinstance(context_artifact, ContextArtifact) and context_artifact.contexts is not None:
            try:
                contexts = [
                    TranslationContextPackage.model_validate(record)
                    for record in read_jsonl(context_artifact.contexts.path)
                ]
            except FileNotFoundError as exc:
                raise PipelineError(f"Context artifact file not found: {exc.filename}") from exc

            summary = ContextBuildSummary()
            resources = TerminologyResources()
            if context_artifact.summary is not None:
                summary = ContextBuildSummary.model_validate(read_json(context_artifact.summary.path))
            if context_artifact.resources is not None:
                resources = TerminologyResources.model_validate(read_json(context_artifact.resources.path))

            doc_id = context_artifact.doc_id or context.run_manifest.doc_id
            if doc_id is None:
                raise PipelineError("Translation requires a resolved document identifier.")
            return doc_id, TranslationContextBundle(
                source_language=context.config.project.source_language,
                target_language=context.config.project.target_language,
                items=contexts,
                summary=summary,
                resources=resources,
                metadata={
                    "run_id": context.run_manifest.run_id,
                    "config_path": str(context.config_path),
                    "doc_id": doc_id,
                    "source_docx": str(context.config.paths.source_docx),
                    "global_translation_notes": list(resources.translation_notes),
                },
            )

        source_docx = context.config.paths.source_docx
        load_artifact = context.dependencies.get(StageName.LOAD_PACKAGE)
        if isinstance(load_artifact, PackageLoadArtifact) and load_artifact.package_snapshot is not None:
            source_docx = load_artifact.package_snapshot.path

        package = PackageLoader().open(source_docx)
        parts = PartDiscoveryService().relevant_parts(package)
        extraction = CandidateNodeExtractor().extract(package=package, parts=parts)
        segmentation = SegmentationService().segment(
            package=package,
            items=extraction.items,
            extraction_summary=extraction.summary,
        )
        resources = TerminologyResourceLoader().load(
            glossary_files=context.config.terminology.all_glossary_files(),
            protected_pattern_files=context.config.protection.all_pattern_files(),
            protected_term_files=context.config.protection.all_protected_term_files(),
            abbreviation_files=context.config.terminology.all_abbreviation_files(),
            translation_note_files=context.config.terminology.all_translation_note_files(),
        )
        built_contexts = ContextBuilderService().build(
            segments=segmentation.segments,
            resources=resources,
            source_language=context.config.project.source_language,
            target_language=context.config.project.target_language,
        )
        return package.doc_id, TranslationContextBundle(
            source_language=context.config.project.source_language,
            target_language=context.config.project.target_language,
            items=list(built_contexts.items),
            summary=built_contexts.summary,
            resources=built_contexts.resources,
            metadata={
                "run_id": context.run_manifest.run_id,
                "config_path": str(context.config_path),
                "doc_id": package.doc_id,
                "source_docx": str(package.source_path),
                "resolved_without_context_artifact": True,
                "global_translation_notes": list(built_contexts.resources.translation_notes),
            },
        )
