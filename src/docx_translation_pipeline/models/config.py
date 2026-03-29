from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from docx_translation_pipeline import SCHEMA_VERSION

from ..core.enums import ArtifactLayout, LogLevel, ProviderKind, StageName, default_enabled_stage_names
from ..core.types import JsonDict, PipelineBaseModel
from ..exceptions import ConfigError


def _default_config_base_dir(config_path: Path) -> Path:
    if config_path.parent.name == "config" and config_path.parent.parent != config_path.parent:
        return config_path.parent.parent
    return config_path.parent


def _resolve_path(path: Path, base_dir: Path) -> Path:
    if path.is_absolute():
        return path
    return (base_dir / path).resolve()


class ProjectConfig(PipelineBaseModel):
    name: str
    source_language: str
    target_language: str

    @model_validator(mode="after")
    def validate_languages(self) -> "ProjectConfig":
        if self.source_language == self.target_language:
            raise ValueError("source_language and target_language must differ.")
        return self


class PathsConfig(PipelineBaseModel):
    source_docx: Path
    working_dir: Path
    output_dir: Path

    @field_validator("source_docx")
    @classmethod
    def validate_docx_path(cls, value: Path) -> Path:
        if value.suffix.lower() != ".docx":
            raise ValueError("source_docx must point to a .docx file.")
        return value

    def resolved(self, base_dir: Path) -> "PathsConfig":
        return self.model_copy(
            update={
                "source_docx": _resolve_path(self.source_docx, base_dir),
                "working_dir": _resolve_path(self.working_dir, base_dir),
                "output_dir": _resolve_path(self.output_dir, base_dir),
            }
        )


class ArtifactsConfig(PipelineBaseModel):
    layout: ArtifactLayout = ArtifactLayout.HYBRID
    reuse_existing: bool = True


class LoggingConfig(PipelineBaseModel):
    level: LogLevel = LogLevel.INFO
    json_output: bool = Field(default=False, validation_alias="json", serialization_alias="json")


class ProviderConfig(PipelineBaseModel):
    kind: ProviderKind = ProviderKind.STUB
    model_name: str | None = None
    batch_size: int = 20
    max_retries: int = 2
    max_review_retries: int = 2
    dry_run: bool = False
    transport: Literal["unconfigured", "static_responses", "openai_compatible"] = "unconfigured"
    temperature: float | None = None
    api_base_url: str | None = None
    endpoint_path: str = "/chat/completions"
    api_key_env_var: str | None = "OPENAI_API_KEY"
    api_key: str | None = Field(default=None, exclude=True, repr=False)
    timeout_seconds: float = 120.0
    response_file: Path | None = None
    response_files: list[Path] = Field(default_factory=list)
    options: JsonDict = Field(default_factory=dict)

    @field_validator("batch_size")
    @classmethod
    def validate_batch_size(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("batch_size must be greater than zero.")
        return value

    @field_validator("max_retries")
    @classmethod
    def validate_max_retries(cls, value: int) -> int:
        if value < 0:
            raise ValueError("max_retries must be zero or greater.")
        return value

    @field_validator("max_review_retries")
    @classmethod
    def validate_max_review_retries(cls, value: int) -> int:
        if value < 0:
            raise ValueError("max_review_retries must be zero or greater.")
        return value

    @field_validator("temperature")
    @classmethod
    def validate_temperature(cls, value: float | None) -> float | None:
        if value is None:
            return value
        if value < 0:
            raise ValueError("temperature must be zero or greater.")
        return value

    @field_validator("endpoint_path")
    @classmethod
    def validate_endpoint_path(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("endpoint_path must not be empty.")
        return value

    @field_validator("timeout_seconds")
    @classmethod
    def validate_timeout_seconds(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("timeout_seconds must be greater than zero.")
        return value

    def resolved(self, base_dir: Path) -> "ProviderConfig":
        return self.model_copy(
            update={
                "response_file": _resolve_path(self.response_file, base_dir) if self.response_file is not None else None,
                "response_files": [_resolve_path(path, base_dir) for path in self.response_files],
            }
        )

    def all_response_files(self) -> list[Path]:
        files: list[Path] = []
        if self.response_file is not None:
            files.append(self.response_file)
        for path in self.response_files:
            if path not in files:
                files.append(path)
        return files


class ProtectionConfig(PipelineBaseModel):
    patterns_file: Path | None = None
    patterns_files: list[Path] = Field(default_factory=list)
    protected_terms_files: list[Path] = Field(default_factory=list)

    def resolved(self, base_dir: Path) -> "ProtectionConfig":
        return self.model_copy(
            update={
                "patterns_file": _resolve_path(self.patterns_file, base_dir) if self.patterns_file is not None else None,
                "patterns_files": [_resolve_path(path, base_dir) for path in self.patterns_files],
                "protected_terms_files": [_resolve_path(path, base_dir) for path in self.protected_terms_files],
            }
        )

    def all_pattern_files(self) -> list[Path]:
        files: list[Path] = []
        if self.patterns_file is not None:
            files.append(self.patterns_file)
        for path in self.patterns_files:
            if path not in files:
                files.append(path)
        return files

    def all_protected_term_files(self) -> list[Path]:
        return list(dict.fromkeys(self.protected_terms_files))


class TerminologyConfig(PipelineBaseModel):
    glossary_file: Path | None = None
    glossary_files: list[Path] = Field(default_factory=list)
    abbreviation_files: list[Path] = Field(default_factory=list)
    translation_notes_file: Path | None = None
    translation_notes_files: list[Path] = Field(default_factory=list)

    def resolved(self, base_dir: Path) -> "TerminologyConfig":
        return self.model_copy(
            update={
                "glossary_file": _resolve_path(self.glossary_file, base_dir) if self.glossary_file is not None else None,
                "glossary_files": [_resolve_path(path, base_dir) for path in self.glossary_files],
                "abbreviation_files": [_resolve_path(path, base_dir) for path in self.abbreviation_files],
                "translation_notes_file": (
                    _resolve_path(self.translation_notes_file, base_dir)
                    if self.translation_notes_file is not None
                    else None
                ),
                "translation_notes_files": [_resolve_path(path, base_dir) for path in self.translation_notes_files],
            }
        )

    def all_glossary_files(self) -> list[Path]:
        files: list[Path] = []
        if self.glossary_file is not None:
            files.append(self.glossary_file)
        for path in self.glossary_files:
            if path not in files:
                files.append(path)
        return files

    def all_abbreviation_files(self) -> list[Path]:
        return list(dict.fromkeys(self.abbreviation_files))

    def all_translation_note_files(self) -> list[Path]:
        files: list[Path] = []
        if self.translation_notes_file is not None:
            files.append(self.translation_notes_file)
        for path in self.translation_notes_files:
            if path not in files:
                files.append(path)
        return files


class QAConfig(PipelineBaseModel):
    fail_on_error: bool = True
    max_issues: int | None = None


class ReinsertConfig(PipelineBaseModel):
    unsafe_disable_review_filters: bool = False
    unsafe_allow_non_translatable_replacement: bool = False
    unsafe_allow_mixed_formatting_replacement: bool = False
    unsafe_ignore_reported_token_mismatch: bool = False


class StagesConfig(PipelineBaseModel):
    enabled: list[StageName] = Field(default_factory=default_enabled_stage_names)
    allow_resume: bool = True
    write_checkpoints: bool = True

    @field_validator("enabled")
    @classmethod
    def deduplicate_enabled(cls, value: list[StageName]) -> list[StageName]:
        deduped: list[StageName] = []
        for stage_name in value:
            if stage_name not in deduped:
                deduped.append(stage_name)
        return deduped


class PipelineConfig(PipelineBaseModel):
    schema_version: str = SCHEMA_VERSION
    project: ProjectConfig
    paths: PathsConfig
    artifacts: ArtifactsConfig = Field(default_factory=ArtifactsConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    provider: ProviderConfig = Field(default_factory=ProviderConfig)
    protection: ProtectionConfig
    terminology: TerminologyConfig
    reinsert: ReinsertConfig = Field(default_factory=ReinsertConfig)
    qa: QAConfig = Field(default_factory=QAConfig)
    stages: StagesConfig = Field(default_factory=StagesConfig)

    def resolve_paths(self, config_path: Path) -> "PipelineConfig":
        base_dir = _default_config_base_dir(config_path)
        return self.model_copy(
            update={
                "paths": self.paths.resolved(base_dir),
                "provider": self.provider.resolved(base_dir),
                "protection": self.protection.resolved(base_dir),
                "terminology": self.terminology.resolved(base_dir),
            }
        )

    def enabled_stage_names(self) -> list[StageName]:
        return list(self.stages.enabled)

    def snapshot(self) -> JsonDict:
        return self.model_dump(mode="json", by_alias=True)


def load_pipeline_config(config_path: Path) -> PipelineConfig:
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {config_path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Config file is not valid TOML: {config_path}") from exc

    try:
        config = PipelineConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"Config validation failed for {config_path}: {exc}") from exc

    return config.resolve_paths(config_path.resolve())
