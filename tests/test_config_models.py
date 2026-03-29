from __future__ import annotations

from pathlib import Path

import pytest

from docx_translation_pipeline.exceptions import ConfigError
from docx_translation_pipeline.models import load_pipeline_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_load_sample_config() -> None:
    config = load_pipeline_config(PROJECT_ROOT / "config" / "pipeline.example.toml")

    assert config.project.name == "18ev2-cs-bg"
    assert config.project.source_language == "cs"
    assert config.project.target_language == "bg"
    assert config.paths.source_docx == (PROJECT_ROOT / "input" / "manual.docx").resolve()
    assert config.provider.kind.value == "llm_json"
    assert config.provider.dry_run is True
    assert config.protection.patterns_file == (PROJECT_ROOT / "config" / "protected_patterns.example.json").resolve()
    assert config.protection.all_protected_term_files() == [
        (PROJECT_ROOT / "config" / "protected_terms.example.tsv").resolve()
    ]
    assert config.terminology.all_abbreviation_files() == [
        (PROJECT_ROOT / "config" / "abbreviations.example.csv").resolve()
    ]


def test_invalid_source_docx_suffix_raises_config_error(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config_path = config_dir / "pipeline.toml"
    config_path.write_text(
        """
[project]
name = "invalid"
source_language = "cs"
target_language = "bg"

[paths]
source_docx = "input/manual.txt"
working_dir = "work"
output_dir = "output"

[protection]
patterns_file = "config/protected_patterns.example.json"

[terminology]
glossary_file = "config/terminology.example.json"
""".strip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigError):
        load_pipeline_config(config_path)
