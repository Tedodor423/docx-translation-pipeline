# Candidate OOXML Node Extraction Schema

This phase extracts **candidate visible text nodes**, not translation segments.

The extraction unit is one visible `w:t` node from a supported OOXML part:

- `word/document.xml`
- `word/header*.xml`
- `word/footer*.xml`
- `word/footnotes.xml`
- `word/endnotes.xml`

## Record Shape

Each extracted item is serialized as a `CandidateTextNode` record.

Important fields:

- `item_id`
  Deterministic identifier derived from `doc_id + part_name + anchor.xml_path`.
- `part_name`
  OOXML part path such as `word/document.xml`.
- `part_role`
  High-level OOXML part role such as `document`, `header`, `footer`, `footnote`, or `endnote`.
- `anchor`
  Stable reinsertion-oriented locator metadata.
- `raw_text`
  Exact text from the `w:t` node.
- `normalized_text`
  Trimmed form used for conservative classification.
- `parent_block_type`
  Current structural container classification, typically `paragraph` or `table_cell`.
- `classification`
  One of:
  - `translatable`
  - `protected`
  - `ambiguous`
- `is_translatable_candidate`
  Convenience boolean derived from `classification`.
- `classification_reason`
  Conservative rule label such as `known_abbreviation` or `standalone_code_like_identifier`.
- `metadata`
  Structured local node metadata for later segmentation and reinsertion debugging.

## Anchor Fields

The extractor currently uses `TextAnchor` with these populated fields:

- `part_name`
- `container_kind`
- `xml_path`
- `container_path`
- `run_xml_path`
- `paragraph_index`
- `table_position`
- `character_start`
- `character_end`
- `hyperlink` when the node is inside `w:hyperlink`

Notes:

- `xml_path` and `run_xml_path` are stable within the same immutable package snapshot.
- `table_position` is currently `[table_index, row_index, cell_index]` and is zero-based.
- `container_kind` reflects the most specific currently supported parent block:
  - `table_cell` if inside `w:tc`
  - otherwise `paragraph`

## Metadata Fields

`metadata` is intentionally structured, not free-form.

Current fields:

- `paragraph_xml_path`
- `table_xml_path`
- `table_row_xml_path`
- `table_cell_xml_path`
- `run_index_in_paragraph`
- `text_index_in_run`
- `xml_space_preserve`
- `in_table`
- `in_hyperlink`
- `ancestor_tags`

All indexes are zero-based.

## Conservative Classification

This phase only performs exact-match whole-node classification.

Protected cases currently include:

- project labels like `HV13.1`, `VV12.1`
- device/item codes like `-B750`
- screen identifiers like `P001`
- pure numeric/control strings like `1234`
- known international abbreviations like `AC`, `DC`, `ETCS`, `GPS`, `HVAC`

Ambiguous cases currently include:

- standalone code-like identifiers such as `AB12`
- unknown short uppercase tokens

Mixed strings such as `ETCS zařízení` remain `translatable` at this stage.

## What Is Still Missing Before Segmentation

The extraction output is intentionally pre-segmentation and incomplete for translation.

Not implemented yet:

- merging adjacent runs or text nodes into logical translation units
- token protection inside mixed strings
- heading/context graph construction
- text box and shape text extraction
- comments extraction
- field result semantics beyond visible `w:t` collection
- reinsertion validation against the extracted anchors

Logical segmentation now builds on top of these candidate nodes. See `docs/segmentation-schema.md` for the current paragraph-level segment and token contracts.
