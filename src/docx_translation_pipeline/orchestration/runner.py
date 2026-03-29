from __future__ import annotations

import logging
from pathlib import Path

from ..core.enums import CheckpointStatus, RunStatus, StageName
from ..exceptions import ArtifactStoreError
from ..logging import configure_logging
from ..models import (
    BaseArtifact,
    ContextArtifact,
    ExportArtifact,
    ExtractionArtifact,
    PackageLoadArtifact,
    PartDiscoveryArtifact,
    PipelineConfig,
    ReinsertionArtifact,
    RunManifest,
    SegmentationArtifact,
    TranslationArtifact,
    ValidationArtifact,
    load_pipeline_config,
)
from ..stages import StageContext
from ..storage import (
    compute_doc_id,
    document_directory,
    config_snapshot_path,
    load_run_manifest,
    log_file_path,
    make_run_id,
    read_json,
    run_directory,
    save_run_manifest,
    stage_manifest_path,
    write_json,
)
from .checkpointing import complete_checkpoint, fail_checkpoint, start_checkpoint
from .registry import DEFAULT_STAGE_REGISTRY, StageDefinition, StageRegistry

LOGGER = logging.getLogger(__name__)

ARTIFACT_MODEL_BY_STAGE: dict[StageName, type[BaseArtifact]] = {
    StageName.LOAD_PACKAGE: PackageLoadArtifact,
    StageName.DISCOVER_PARTS: PartDiscoveryArtifact,
    StageName.EXTRACT_CONTENT: ExtractionArtifact,
    StageName.SEGMENT_PROTECT: SegmentationArtifact,
    StageName.BUILD_CONTEXT: ContextArtifact,
    StageName.TRANSLATE: TranslationArtifact,
    StageName.REINSERT: ReinsertionArtifact,
    StageName.VALIDATE: ValidationArtifact,
    StageName.EXPORT: ExportArtifact,
}


def list_stage_names(registry: StageRegistry = DEFAULT_STAGE_REGISTRY) -> list[StageName]:
    return registry.names()


def _load_artifact_from_manifest(
    *,
    stage_name: StageName,
    manifest_path: Path,
) -> BaseArtifact:
    artifact_model = ARTIFACT_MODEL_BY_STAGE[stage_name]
    payload = read_json(manifest_path)
    return artifact_model.model_validate(payload)


def _resolved_doc_id(
    *,
    config: PipelineConfig,
    manifest: RunManifest,
) -> str | None:
    if manifest.doc_id:
        return manifest.doc_id
    source_docx = config.paths.source_docx
    if not source_docx.exists():
        return None
    return compute_doc_id(source_docx)


def _candidate_artifact_manifest_path(
    *,
    config: PipelineConfig,
    manifest: RunManifest,
    definition: StageDefinition,
) -> Path | None:
    doc_id = _resolved_doc_id(config=config, manifest=manifest)
    if doc_id is None:
        return None
    document_dir = document_directory(config.paths.working_dir, doc_id)
    return stage_manifest_path(document_dir, definition.order, definition.name)


def _load_existing_stage_artifact(
    *,
    config: PipelineConfig,
    manifest: RunManifest,
    definition: StageDefinition,
) -> BaseArtifact | None:
    checkpoint = manifest.checkpoint_for(definition.name)
    candidate_paths: list[Path] = []
    if checkpoint is not None and checkpoint.artifact_manifest_path is not None:
        candidate_paths.append(checkpoint.artifact_manifest_path)
    candidate_path = _candidate_artifact_manifest_path(config=config, manifest=manifest, definition=definition)
    if candidate_path is not None and candidate_path not in candidate_paths:
        candidate_paths.append(candidate_path)

    for path in candidate_paths:
        if not path.exists():
            continue
        try:
            artifact = _load_artifact_from_manifest(stage_name=definition.name, manifest_path=path)
            if artifact.doc_id and manifest.doc_id is None:
                manifest.doc_id = artifact.doc_id
            return artifact
        except Exception:
            LOGGER.warning(
                "Could not load existing artifact manifest for stage %s from %s; the stage will be rerun if needed.",
                definition.name.value,
                path,
                exc_info=True,
            )
    return None


def _seed_completed_outputs(
    *,
    config: PipelineConfig,
    manifest: RunManifest,
    stage_definitions: list[StageDefinition],
) -> dict[StageName, object]:
    outputs: dict[StageName, object] = {}
    for definition in stage_definitions:
        checkpoint = manifest.checkpoint_for(definition.name)
        if checkpoint is None or checkpoint.status != CheckpointStatus.COMPLETED:
            continue
        artifact = _load_existing_stage_artifact(
            config=config,
            manifest=manifest,
            definition=definition,
        )
        if artifact is not None:
            outputs[definition.name] = artifact
    return outputs


def _ensure_dependency_outputs(
    *,
    config: PipelineConfig,
    manifest: RunManifest,
    outputs: dict[StageName, object],
    definition: StageDefinition,
    registry: StageRegistry,
) -> None:
    for dependency_name in definition.dependencies:
        if dependency_name in outputs:
            continue
        dependency_definition = registry.get(dependency_name)
        artifact = _load_existing_stage_artifact(
            config=config,
            manifest=manifest,
            definition=dependency_definition,
        )
        if artifact is not None:
            outputs[dependency_name] = artifact


def _selected_stage_definitions(
    *,
    registry: StageRegistry,
    config: PipelineConfig,
    from_stage: StageName | None = None,
    to_stage: StageName | None = None,
) -> list[StageDefinition]:
    enabled = set(config.enabled_stage_names())
    return [
        definition
        for definition in registry.between(from_stage=from_stage, to_stage=to_stage)
        if definition.name in enabled
    ]


def _new_run_manifest(
    *,
    run_id: str,
    config_path: Path,
    config: PipelineConfig,
    selected_stages: list[StageDefinition],
) -> RunManifest:
    run_dir = run_directory(config.paths.working_dir, run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    snapshot_path = config_snapshot_path(config.paths.working_dir, run_id)
    write_json(snapshot_path, config.snapshot())

    manifest = RunManifest(
        run_id=run_id,
        config_path=config_path,
        config_snapshot_path=snapshot_path,
        working_dir=config.paths.working_dir,
        output_dir=config.paths.output_dir,
        run_dir=run_dir,
        selected_stages=[definition.name for definition in selected_stages],
    )
    save_run_manifest(manifest)
    return manifest


def _load_or_create_manifest(
    *,
    config_path: Path,
    config: PipelineConfig,
    selected_stages: list[StageDefinition],
    run_id: str | None,
    resume: bool,
) -> RunManifest:
    effective_run_id = run_id or make_run_id()
    if resume:
        return load_run_manifest(config.paths.working_dir, effective_run_id)
    return _new_run_manifest(
        run_id=effective_run_id,
        config_path=config_path,
        config=config,
        selected_stages=selected_stages,
    )


def _prepare_execution(
    *,
    config_path: Path,
    from_stage: StageName | None = None,
    to_stage: StageName | None = None,
    run_id: str | None = None,
    resume: bool = False,
    dry_run: bool | None = None,
    registry: StageRegistry = DEFAULT_STAGE_REGISTRY,
) -> tuple[PipelineConfig, RunManifest, list[StageDefinition]]:
    resolved_config_path = config_path.resolve()
    config = load_pipeline_config(resolved_config_path)
    if dry_run is True and not config.provider.dry_run:
        config = config.model_copy(
            update={
                "provider": config.provider.model_copy(update={"dry_run": True}),
            }
        )
    selected_stages = _selected_stage_definitions(
        registry=registry,
        config=config,
        from_stage=from_stage,
        to_stage=to_stage,
    )
    if not selected_stages:
        raise ArtifactStoreError("No enabled stages were selected for execution.")

    manifest = _load_or_create_manifest(
        config_path=resolved_config_path,
        config=config,
        selected_stages=selected_stages,
        run_id=run_id,
        resume=resume,
    )

    configure_logging(
        level=config.logging.level.value,
        json_output=config.logging.json_output,
        log_file=log_file_path(config.paths.working_dir, manifest.run_id),
    )

    LOGGER.info("Prepared run %s with %d stage(s).", manifest.run_id, len(selected_stages))
    return config, manifest, selected_stages


def _execute_stages(
    *,
    config_path: Path,
    config: PipelineConfig,
    manifest: RunManifest,
    stage_definitions: list[StageDefinition],
    registry: StageRegistry,
    resume: bool,
) -> RunManifest:
    outputs = _seed_completed_outputs(
        config=config,
        manifest=manifest,
        stage_definitions=stage_definitions,
    )

    for definition in stage_definitions:
        _ensure_dependency_outputs(
            config=config,
            manifest=manifest,
            outputs=outputs,
            definition=definition,
            registry=registry,
        )

        checkpoint = manifest.checkpoint_for(definition.name)
        if (
            resume
            and checkpoint is not None
            and checkpoint.status == CheckpointStatus.COMPLETED
            and definition.name in outputs
        ):
            LOGGER.info(
                "Skipping completed stage %s and reusing existing artifact manifest.",
                definition.name.value,
            )
            continue

        LOGGER.info("Starting stage %s.", definition.name.value)
        start_checkpoint(manifest, definition.name)
        save_run_manifest(manifest)

        stage = registry.create(definition.name)
        context = StageContext(
            config=config,
            config_path=config_path,
            run_manifest=manifest,
            stage_name=definition.name,
            working_dir=config.paths.working_dir,
            output_dir=config.paths.output_dir,
            run_dir=manifest.run_dir,
            dependencies={name: outputs[name] for name in definition.dependencies if name in outputs},
        )

        artifact_manifest_path = None
        try:
            outputs[definition.name] = stage.run(context)
            if isinstance(outputs[definition.name], BaseArtifact):
                artifact = outputs[definition.name]
                if artifact.doc_id and manifest.doc_id is None:
                    manifest.doc_id = artifact.doc_id
                if artifact.artifact_dir is not None:
                    artifact_manifest_path = artifact.artifact_dir / "manifest.json"
                    write_json(artifact_manifest_path, artifact)
        except Exception as exc:
            fail_checkpoint(manifest, definition.name, exc)
            save_run_manifest(manifest)
            LOGGER.exception("Stage %s failed.", definition.name.value)
            raise

        complete_checkpoint(manifest, definition.name, artifact_manifest_path=artifact_manifest_path)
        save_run_manifest(manifest)
        LOGGER.info("Completed stage %s.", definition.name.value)

    manifest.status = RunStatus.COMPLETED
    save_run_manifest(manifest)
    return manifest


def run_pipeline(
    *,
    config_path: Path,
    from_stage: StageName | None = None,
    to_stage: StageName | None = None,
    run_id: str | None = None,
    resume: bool = False,
    dry_run: bool | None = None,
    registry: StageRegistry = DEFAULT_STAGE_REGISTRY,
) -> RunManifest:
    config, manifest, selected_stages = _prepare_execution(
        config_path=config_path,
        from_stage=from_stage,
        to_stage=to_stage,
        run_id=run_id,
        resume=resume,
        dry_run=dry_run,
        registry=registry,
    )
    return _execute_stages(
        config_path=config_path.resolve(),
        config=config,
        manifest=manifest,
        stage_definitions=selected_stages,
        registry=registry,
        resume=resume,
    )


def run_single_stage(
    *,
    config_path: Path,
    stage_name: StageName,
    run_id: str | None = None,
    resume: bool = False,
    dry_run: bool | None = None,
    registry: StageRegistry = DEFAULT_STAGE_REGISTRY,
) -> RunManifest:
    return run_pipeline(
        config_path=config_path,
        from_stage=stage_name,
        to_stage=stage_name,
        run_id=run_id,
        resume=resume,
        dry_run=dry_run,
        registry=registry,
    )


def show_run_manifest(*, working_dir: Path, run_id: str) -> RunManifest:
    return load_run_manifest(working_dir.resolve(), run_id)
