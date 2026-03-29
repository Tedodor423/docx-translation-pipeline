from __future__ import annotations


class PipelineError(Exception):
    """Base exception for pipeline-related failures."""


class ConfigError(PipelineError):
    """Raised when configuration loading or validation fails."""


class StageNotImplementedError(PipelineError, NotImplementedError):
    """Raised when a declared pipeline stage has no implementation yet."""


class ArtifactStoreError(PipelineError):
    """Raised when artifact or manifest persistence fails."""
