# DOCX Translation Pipeline

For a full architecture and module-level overview of the repository, see [CODEBASE_SUMMARY.md](CODEBASE_SUMMARY.md).

This repository contains the initial architecture and early implementation for a production-oriented DOCX translation pipeline focused on OOXML fidelity.

## Core Invariant

Only visible translatable text may change.

Everything else must remain structurally intact:

- DOCX package integrity
- OOXML part layout
- bookmarks and cross-references
- field mechanisms
- styling structure
- hyperlinks and relationship wiring
- protected identifiers, project designations, and technical codes

The current implementation intentionally stays narrow. It already implements:

- DOCX package loading from `.docx` as a read-only ZIP package
- `[Content_Types].xml` parsing
- relationship parsing from `.rels` parts
- package entry enumeration with `PackagePart` metadata
- conservative discovery of core text-bearing OOXML parts
- candidate visible-text extraction from supported OOXML parts
- conservative logical segmentation at paragraph/block level
- inline token protection for protected identifiers and OOXML boundaries
- terminology loading from JSON and CSV/TSV resources
- translation-ready context package building with glossary and protected-string matches
- deterministic translation request and prompt generation
- a pluggable JSON-validated LLM translation wrapper with dry-run, static-response, and live OpenAI-compatible transport support
- conservative reinsertion of translated visible text back into supported OOXML blocks
- final DOCX export packaging from rebuilt reinsertion outputs with explicit export reporting
- DOCX rebuild from the original package bytes with modified-part replacement only
- structural and consistency QA reporting over translated DOCX outputs
- resumable stage orchestration with per-stage artifact manifests and run checkpoints
- CLI inspection commands for package and part metadata

It still does **not** yet implement:

- live transports beyond the current OpenAI-compatible chat-completions transport
- production-grade validation of unsupported OOXML feature classes such as text boxes, comments, and shape text

## Project Structure

- `src/docx_translation_pipeline/models/`
  Durable Pydantic contracts for config, OOXML text anchors, segments, translation requests/results, QA issues, stage artifacts, and run manifests.
- `src/docx_translation_pipeline/ooxml/`
  Low-level OOXML constants and XML helpers. This layer now includes the safe `lxml` parser configuration, namespace utilities, and future XPath-addressing helpers.
- `src/docx_translation_pipeline/package/`
  DOCX package loading, relationship parsing, part enumeration, and relevant-part discovery services.
- `src/docx_translation_pipeline/text/`
  Candidate node extraction, conservative segmentation, token protection, terminology loading, and translation-context services.
- `src/docx_translation_pipeline/providers/`
  Translation provider abstraction, deterministic prompt builder, strict JSON parser, pluggable transport layer, and local dry-run/static-response execution helpers.
- `src/docx_translation_pipeline/storage/`
  Deterministic JSON and JSONL artifact IO, content hashing, and run-manifest persistence.
- `src/docx_translation_pipeline/stages/`
  Thin stage classes that define pipeline boundaries and typed outputs.
- `src/docx_translation_pipeline/orchestration/`
  Stage registry, checkpointing, rerun behavior, and the runner used by the CLI.
- `src/docx_translation_pipeline/cli.py`
  Minimal `argparse` entrypoint. The CLI stays thin and delegates real work to the orchestration layer.

For live transport configuration details and example commands, see [docs/translation-provider.md](docs/translation-provider.md).
For a practical small-sample workflow before attempting the full manual, see [docs/pilot-run.md](docs/pilot-run.md).

## Why Exact Text Anchors Exist Before Reinsertion

Later reinsertion must update only the intended visible text ranges without damaging neighboring runs, fields, hyperlinks, table structure, text boxes, or bookmarks. The `TextAnchor`, `CandidateTextNode`, `Segment`, and `Token` models therefore exist now so later stages have a precise contract for how visible text and inline structural boundaries are addressed inside original OOXML parts.

## Planned Stage Graph

The current stage registry defines these business stages in order:

1. `load_package`
2. `discover_parts`
3. `extract_content`
4. `segment_protect`
5. `build_context`
6. `translate`
7. `reinsert`
8. `validate`
9. `export`

The orchestration layer is not treated as a business stage. It owns ordering, checkpointing, resume behavior, and run-manifest persistence.

At the moment, all declared stages through `export` are implemented. The export stage promotes the rebuilt DOCX from reinsertion into a final output path and writes an explicit export report, but document-feature support remains intentionally conservative.

## Orchestration Flow

The CLI now supports three practical orchestration modes:

- end-to-end run through export:
  `python -m docx_translation_pipeline run --config config/pipeline.example.toml`
- resume an interrupted run without recomputing completed stages:
  `python -m docx_translation_pipeline run --config config/pipeline.example.toml --run-id <run-id> --resume`
- run one stage independently using previously saved document artifacts:
  `python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name qa`

Useful orchestration notes:

- `run --dry-run` and `stage --dry-run` force provider dry-run mode for that execution.
- `stage --name translate`, `stage --name reinsert`, and `stage --name qa` can reuse prior artifacts from `work/documents/<doc_id>/...` when those manifests exist.
- `show-run --run-id <run-id>` prints the persisted run manifest, including checkpoint state and any failure details.
- `list-stages --verbose` shows internal stage names, dependencies, and friendly aliases such as `extract`, `segment`, `build-context`, `rebuild`, and `qa`.

## Pilot Mode

The CLI now includes a dedicated pilot workflow:

```bash
python -m docx_translation_pipeline pilot-run --config config/pilot.example.toml --pilot-id sample-dryrun --segment-limit 25 --dry-run --to-stage export
```

Pilot mode keeps everything isolated under:

- `work/pilots/<pilot_id>/`
- `output/pilots/<pilot_id>/`

It supports:

- `--part-name` for exact OOXML part names
- `--part-role` for coarse part-role filtering
- `--segment-id` for exact logical segment selection
- `--segment-offset` and `--segment-limit` for small contiguous logical slices

It does not currently support page-range selection.

## Current Feature Support

The current support envelope is intentionally conservative:

| Feature | Status | Notes |
| --- | --- | --- |
| Plain paragraphs | Fully supported | Safe for visible paragraph text in supported parts when reinsertion does not need unsafe mixed-style redistribution. |
| Tables | Fully supported | Table-cell paragraphs follow the same extraction, segmentation, translation, reinsertion, and QA path as body text. |
| Headers / footers | Fully supported | Supported when represented as normal visible paragraph content. |
| Footnotes / endnotes | Fully supported | Supported for visible paragraph content in the standard Word footnote/endnote parts. |
| Hyperlinks | Partially supported | Visible text and OOXML boundaries are preserved, but hyperlink functionality is not exercised automatically. |
| Bookmarks | Partially supported | Bookmark placement is preserved structurally, but navigability is not validated automatically. |
| Field-like structures | Partially supported | Visible field results and boundary tokens are handled conservatively; advanced field semantics are not interpreted. |
| Highlighted text semantics | Partially supported | Highlight is surfaced into warnings and metadata, but not semantically modeled. |
| Mixed formatting across runs | Partially supported | Safe same-style groups are reinserted; risky mixed-style redistribution is skipped for review. |
| Text boxes (`w:txbxContent`) | Partially supported | Extracted and reinserted conservatively as text-box paragraphs; broader shape-text behavior is still not fully validated. |
| Shape text beyond `w:txbxContent` | Unsupported | Still outside the current extraction/reinsertion support set. |
| Comments | Unsupported | Discovered at package level but not translated or reinserted. |
| Image-contained text | Unsupported | No OCR or image-text handling is implemented. |

## Artifact Layout

The project is prepared for a hybrid artifact layout:

```text
work/
├─ documents/
│  └─ {doc_id}/
│     ├─ 01_load_package/
│     │  └─ manifest.json
│     ├─ 02_discover_parts/
│     │  ├─ manifest.json
│     │  └─ parts.jsonl
│     ├─ 03_extract_content/
│     │  ├─ candidate_nodes.jsonl
│     │  ├─ manifest.json
│     │  └─ summary.json
│     ├─ 04_segment_protect/
│     │  ├─ manifest.json
│     │  ├─ segments.jsonl
│     │  ├─ summary.json
│     │  └─ tokens.jsonl
│     ├─ 05_build_context/
│     │  ├─ contexts.jsonl
│     │  ├─ manifest.json
│     │  ├─ resources.json
│     │  └─ summary.json
│     ├─ 06_translate/
│     │  ├─ attempts.jsonl
│     │  ├─ manifest.json
│     │  ├─ prompts.jsonl
│     │  ├─ request.json
│     │  ├─ result.json
│     │  └─ summary.json
│     ├─ 07_reinsert/
│     │  ├─ attention_segments.jsonl
│     │  ├─ manifest.json
│     │  ├─ report.json
│     │  ├─ segment_actions.jsonl
│     │  └─ translated_package.docx
│     ├─ 08_validate/
│     │  ├─ issues.jsonl
│     │  ├─ manifest.json
│     │  ├─ qa_report.json
│     │  └─ summary.txt
│     ├─ 09_export/
│     │  ├─ export_report.json
│     │  └─ manifest.json
│     └─ ...
└─ runs/
   └─ {run_id}/
      ├─ run_manifest.json
      ├─ config.snapshot.json
      └─ logs/pipeline.log
```

Document-scoped artifacts are intended to be reusable and deterministic. Run-scoped manifests keep the audit trail for resumable execution.

## Development Notes

- Future OOXML extraction logic should plug into `package/` and `ooxml/`, then return typed artifacts through `stages/extract_content.py`.
- Candidate node extraction is intentionally pre-segmentation. One `w:t` node is not treated as one translation segment.
- Segment protection is intentionally conservative. It keeps paragraph/block grouping, preserves inline OOXML boundaries as placeholders, and flags ambiguous blocks for review instead of guessing.
- Context building is also conservative. It uses glossary/protected-term resources plus compact neighbor text and optional heading-like hints, without doing translation or reinsertion.
- Translation prompt building is deterministic by design: stable batch ordering, explicit JSON schema, fixed instruction templates, and no timestamp-dependent prompt content.
- The JSON LLM wrapper supports dry-run, local static-response validation, and a live OpenAI-compatible transport without hard-wiring the rest of the pipeline to one backend.
- See `docs/extraction-schema.md` for the candidate-node schema, `docs/segmentation-schema.md` for the logical segment/token schema, `docs/terminology-formats.md` for the supported terminology formats, and `docs/translation-provider.md` for prompt and provider notes.
- See `docs/support-boundaries.md` for the central support matrix, reason codes, and operator review guidance.
- See `docs/retry-pass.md` for the bounded retry selection rule, retry flow, and final retry artifacts.
- See `docs/hardening-gap-analysis.md` for the current support matrix, pilot-run checklist, and manual-inspection guidance.
- Relevant-part detection is currently conservative by design. It guarantees the main document, headers, footers, footnotes, endnotes, and comments, then leaves room for broader text-bearing part discovery later.
- Future reinsertion logic beyond the current conservative block-level implementation should still consume `TranslationArtifact` plus exact anchors and token registries from `ExtractionArtifact`, `SegmentationArtifact`, and `ContextArtifact`; it should not invent new anchor formats.
- New translation providers should implement the provider interface in `providers/base.py` and register through `providers/__init__.py` without changing CLI code.
- New QA rules should produce `QAIssue` entries and compose into `QAReport` without coupling to packaging or export internals.

## Sample End-To-End Workflow

```bash
python -m pip install -e .[dev]
python -m docx_translation_pipeline list-stages --verbose
python -m docx_translation_pipeline validate-config --config config/pipeline.example.toml
python -m docx_translation_pipeline inspect-docx path/to/manual.docx
python -m docx_translation_pipeline run --config config/pipeline.example.toml --dry-run
python -m docx_translation_pipeline show-run --run-id <run-id>
python -m docx_translation_pipeline run --config config/pipeline.example.toml --run-id <run-id> --resume
```

For explicit stage-by-stage execution:

```bash
python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name load
python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name extract
python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name segment
python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name build-context
python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name translate --dry-run
python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name rebuild
python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name qa
python -m docx_translation_pipeline stage --config config/pipeline.example.toml --name export
```

For standalone artifact-oriented commands:

```bash
python -m docx_translation_pipeline extract-nodes path/to/manual.docx --out nodes.json
python -m docx_translation_pipeline segment-text path/to/manual.docx --out segments.json
python -m docx_translation_pipeline build-payloads --segments segments.json --out payloads.json --terminology config/terminology.example.json --protected config/protected_terms.example.tsv --abbreviations config/abbreviations.example.csv
python -m docx_translation_pipeline translate-segments payloads.json --out translations.json --dry-run
python -m docx_translation_pipeline rebuild-docx path/to/manual.docx translations.json --out translated.docx
python -m docx_translation_pipeline qa-report --source-docx path/to/manual.docx --nodes nodes.json --segments segments.json --translations translations.json --docx translated.docx --out qa_report.json
python -m docx_translation_pipeline export-docx --source-docx path/to/manual.docx --rebuilt-docx translated.docx --reinsert-report translated.report.json --qa-report qa_report.json --out final_translated.docx
```

## Practical Notes

- Start with a short, structurally representative DOCX slice before touching the full railway manual.
- Keep `provider.dry_run = true` or use `run --dry-run` for the first orchestration pass so you can verify artifacts, prompts, and checkpoints without live translation calls.
- Review `03_extract_content/summary.json`, `04_segment_protect/summary.json`, `06_translate/result.json`, `07_reinsert/report.json`, `07_reinsert/attention_segments.jsonl`, `08_validate/qa_report.json`, and `09_export/export_report.json` on every pilot run.
- Do not treat the current pipeline as universally production-hard. It is conservative and intentionally skips unsupported or risky OOXML cases rather than forcing reinsertion.
- See `docs/hardening-gap-analysis.md` for the fuller pilot checklist, support matrix, and manual-inspection guidance for large manuals.
