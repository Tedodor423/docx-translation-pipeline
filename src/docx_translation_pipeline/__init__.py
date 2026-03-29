from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

SCHEMA_VERSION = "1.0.0"

try:
    __version__ = version("docx-translation-pipeline")
except PackageNotFoundError:
    __version__ = "0.1.0"

__all__ = ["SCHEMA_VERSION", "__version__"]
