from __future__ import annotations

import json
from pathlib import Path

import pytest

from docx_translation_pipeline.cli import main
from tests.docx_samples import write_candidate_docx, write_pipeline_test_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_list_stages_smoke(capsys) -> None:
    exit_code = main(["list-stages"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.out.strip().splitlines() == [
        "load_package",
        "discover_parts",
        "extract_content",
        "segment_protect",
        "build_context",
        "translate",
        "reinsert",
        "validate",
        "export",
    ]


def test_validate_config_smoke(capsys) -> None:
    exit_code = main(["validate-config", "--config", str(PROJECT_ROOT / "config" / "pipeline.example.toml")])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "Config OK:" in captured.out


def test_run_creates_manifest_and_fails_cleanly(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    config_path = write_pipeline_test_config(tmp_path)

    exit_code = main(["run", "--config", str(config_path), "--run-id", "smoke-run"])
    captured = capsys.readouterr()

    manifest_path = tmp_path / "work" / "runs" / "smoke-run" / "run_manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert exit_code == 2
    assert "reinsert" in captured.err
    assert manifest_path.exists()
    assert manifest_data["status"] == "failed"
    assert manifest_data["checkpoints"][0]["stage_name"] == "load_package"
    assert manifest_data["checkpoints"][0]["status"] == "completed"
    assert manifest_data["checkpoints"][1]["stage_name"] == "discover_parts"
    assert manifest_data["checkpoints"][1]["status"] == "completed"
    assert manifest_data["checkpoints"][2]["stage_name"] == "extract_content"
    assert manifest_data["checkpoints"][2]["status"] == "completed"
    assert manifest_data["checkpoints"][3]["stage_name"] == "segment_protect"
    assert manifest_data["checkpoints"][3]["status"] == "completed"
    assert manifest_data["checkpoints"][4]["stage_name"] == "build_context"
    assert manifest_data["checkpoints"][4]["status"] == "completed"
    assert manifest_data["checkpoints"][5]["stage_name"] == "translate"
    assert manifest_data["checkpoints"][5]["status"] == "completed"
    assert manifest_data["checkpoints"][6]["stage_name"] == "reinsert"
    assert manifest_data["checkpoints"][6]["status"] == "failed"
    assert manifest_data["doc_id"]


def test_single_stage_extract_content_succeeds(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    config_path = write_pipeline_test_config(tmp_path)

    exit_code = main(
        ["stage", "--config", str(config_path), "--name", "extract_content", "--run-id", "single-stage-run"]
    )
    captured = capsys.readouterr()

    manifest_path = tmp_path / "work" / "runs" / "single-stage-run" / "run_manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert manifest_data["status"] == "completed"
    assert manifest_data["checkpoints"][0]["stage_name"] == "extract_content"
    assert manifest_data["checkpoints"][0]["status"] == "completed"


def test_inspect_docx_smoke(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "inspect.docx")
    exit_code = main(["inspect-docx", str(docx_path)])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)

    assert exit_code == 0
    assert payload["entry_count"] == 9
    assert payload["relevant_text_part_count"] == 6
    assert {item["part_name"] for item in payload["relevant_parts"]} == {
        "word/document.xml",
        "word/header1.xml",
        "word/footer1.xml",
        "word/footnotes.xml",
        "word/endnotes.xml",
        "word/comments.xml",
    }


def test_list_parts_relevant_json_smoke(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "parts.docx")
    exit_code = main(["list-parts", str(docx_path), "--relevant-only", "--json"])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)

    assert exit_code == 0
    assert len(payload) == 6
    assert {item["part_name"] for item in payload} == {
        "word/document.xml",
        "word/header1.xml",
        "word/footer1.xml",
        "word/footnotes.xml",
        "word/endnotes.xml",
        "word/comments.xml",
    }


def test_extract_nodes_cli_writes_json(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "extract.docx")
    out_path = tmp_path / "nodes.json"

    exit_code = main(["extract-nodes", str(docx_path), "--out", str(out_path)])
    captured = capsys.readouterr()
    payload = json.loads(out_path.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert "Wrote" in captured.out
    assert payload["item_count"] == 22
    assert payload["protected_count"] == 5
    assert payload["ambiguous_count"] == 1
    assert payload["translatable_count"] == 16


def test_segment_text_cli_writes_json(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "segment.docx")
    out_path = tmp_path / "segments.json"

    exit_code = main(["segment-text", str(docx_path), "--out", str(out_path)])
    captured = capsys.readouterr()
    payload = json.loads(out_path.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert "Wrote" in captured.out
    assert payload["logical_segment_count"] == 16
    assert payload["token_count"] == 14
    assert payload["review_segment_count"] == 1


def test_single_stage_segment_protect_succeeds(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    config_path = write_pipeline_test_config(tmp_path)

    exit_code = main(
        ["stage", "--config", str(config_path), "--name", "segment_protect", "--run-id", "segment-only-run"]
    )
    captured = capsys.readouterr()

    manifest_path = tmp_path / "work" / "runs" / "segment-only-run" / "run_manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert manifest_data["status"] == "completed"
    assert manifest_data["checkpoints"][0]["stage_name"] == "segment_protect"
    assert manifest_data["checkpoints"][0]["status"] == "completed"


def test_build_payloads_cli_writes_json(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "payload.docx")
    segments_path = tmp_path / "segments.json"
    payload_path = tmp_path / "payloads.json"
    terminology_path = tmp_path / "terminology.json"
    protected_path = tmp_path / "protected.tsv"
    abbreviations_path = tmp_path / "abbreviations.csv"

    terminology_path.write_text(
        """
{
  "entries": [
    {
      "source": "Displayed ref text",
      "target": "Показан референтен текст",
      "note": "CLI payload test glossary entry."
    }
  ]
}
""".strip(),
        encoding="utf-8",
    )
    protected_path.write_text(
        """
term\tpreserve_reason\tnotes\tcase_sensitive
HV13.1\tProject car designations must remain unchanged.\tCLI payload test protected term.\ttrue
""".strip(),
        encoding="utf-8",
    )
    abbreviations_path.write_text(
        """
source,target,preserve,notes,case_sensitive
ETCS,ETCS,true,International abbreviation remains unchanged.,true
""".strip(),
        encoding="utf-8",
    )

    assert main(["segment-text", str(docx_path), "--out", str(segments_path)]) == 0
    exit_code = main(
        [
            "build-payloads",
            "--segments",
            str(segments_path),
            "--out",
            str(payload_path),
            "--terminology",
            str(terminology_path),
            "--protected",
            str(protected_path),
            "--abbreviations",
            str(abbreviations_path),
        ]
    )
    captured = capsys.readouterr()
    payload = json.loads(payload_path.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert "Wrote" in captured.out
    assert payload["summary"]["context_count"] == 16
    assert payload["summary"]["matched_terminology_count"] >= 1
    assert payload["summary"]["matched_protected_count"] >= 1


def test_translate_segments_cli_dry_run_writes_json(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    docx_path = write_candidate_docx(tmp_path / "translate.docx")
    segments_path = tmp_path / "segments.json"
    payload_path = tmp_path / "payloads.json"
    translation_path = tmp_path / "translations.json"

    assert main(["segment-text", str(docx_path), "--out", str(segments_path)]) == 0
    assert main(["build-payloads", "--segments", str(segments_path), "--out", str(payload_path)]) == 0

    exit_code = main(["translate-segments", str(payload_path), "--out", str(translation_path), "--dry-run"])
    captured = capsys.readouterr()
    payload = json.loads(translation_path.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert "Wrote" in captured.out
    assert payload["dry_run"] is True
    assert payload["summary"]["segment_count"] == 16
    assert payload["summary"]["needs_review_count"] == 16
    assert payload["summary"]["issue_counts_by_code"]["provider.dry_run"] == 16
    assert (tmp_path / "translations.prompts.jsonl").exists()
    assert (tmp_path / "translations.attempts.jsonl").exists()
    assert (tmp_path / "translations.request.json").exists()


def test_single_stage_translate_dry_run_succeeds(tmp_path: Path, capsys) -> None:
    pytest.importorskip("lxml")

    config_path = write_pipeline_test_config(tmp_path)

    exit_code = main(["stage", "--config", str(config_path), "--name", "translate", "--run-id", "translate-only-run"])
    captured = capsys.readouterr()

    manifest_path = tmp_path / "work" / "runs" / "translate-only-run" / "run_manifest.json"
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert exit_code == 0
    assert manifest_data["status"] == "completed"
    assert manifest_data["checkpoints"][0]["stage_name"] == "translate"
    assert manifest_data["checkpoints"][0]["status"] == "completed"
