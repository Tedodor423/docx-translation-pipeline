# Support Boundaries

This pipeline uses one central support matrix in code at `src/docx_translation_pipeline/core/support.py`.

The matrix does not expand feature support. It only makes the current boundary explicit and auditable.

## Support Levels

- `fully_supported`
  - the current pipeline is intended to handle this structure end to end within its current architecture
- `partially_supported`
  - the structure is processed conservatively, but operator review is still required because semantics or edge cases are not fully validated
- `unsupported`
  - the structure must not be treated as successfully handled; it is skipped, surfaced for review, or left unchanged

## Current Matrix

Fully supported:

- `fully_supported_plain_paragraph`
- `fully_supported_table`
- `fully_supported_header_footer`
- `fully_supported_footnote_endnote`

Partially supported:

- `partial_hyperlink`
- `partial_bookmark_span`
- `partial_field_structure`
- `partial_textbox`
- `partial_highlight_semantics`
- `mixed_formatting_risk`

Unsupported:

- `unsupported_textbox`
- `unsupported_shape_text`
- `unsupported_comment`
- `unsupported_content_control`
- `unsupported_image_text`
- `unsupported_structure`

## How These Decisions Flow

- Extraction:
  - candidate nodes carry `support_level` and `support_reasons`
  - skipped unsupported contexts are counted explicitly in extraction summaries
- Segmentation:
  - block-level segments inherit and aggregate support reasons from extracted nodes and inline token types
  - risky partial cases such as highlight semantics are marked for review
- Reinsertion:
  - unsupported segments are skipped with explicit reason codes
  - late-discovered reinsertion risks such as `mixed_formatting_risk` are reported explicitly
- QA:
  - support-boundary issues appear as structured QA findings with deterministic reason codes
- Export:
  - the final export report carries support counts and warns when partial or unsupported structures were present

## Operator Guidance

The most important files to inspect are:

- `03_extract_content/summary.json`
- `04_segment_protect/summary.json`
- `07_reinsert/report.json`
- `07_reinsert/attention_segments.jsonl`
- `08_validate/qa_report.json`
- `09_export/export_report.json`

If `unsupported` counts are non-zero, do not assume the DOCX was fully handled.

If `partially_supported` counts are non-zero, treat the run as review-required even if the package was rebuilt successfully.
