# Logical Segmentation And Token Protection Schema

This phase converts extracted `CandidateTextNode` records into conservative, translation-ready `Segment` records.

The current segmentation unit is a **coherent paragraph-level or block-level unit**:

- document paragraphs
- table-cell paragraphs
- header/footer paragraphs
- footnote/endnote paragraphs

This phase does **not** yet do aggressive sentence splitting inside a paragraph.

## Segment Shape

Each logical segment is serialized as a `Segment` record.

Important fields:

- `segment_id`
  Deterministic identifier derived from `doc_id + part_name + block_id + sequence_index`.
- `part_name`
  OOXML part path such as `word/document.xml`.
- `block_id`
  Deterministic identifier for the original OOXML block, currently the paragraph-level source block.
- `block_xml_path`
  Stable path-like locator for the source OOXML paragraph block.
- `source_item_ids`
  Ordered references back to the extracted `CandidateTextNode` items that contributed visible text to the segment.
- `plain_source_text`
  Visible source text with OOXML flow effects represented literally, for example line breaks as `\n` and tabs as `\t`.
- `source_text_with_tokens`
  Translation-facing source string where protected identifiers and inline structure boundaries are replaced by placeholders.
- `tokens`
  Segment-local token registry that maps each placeholder back to the original OOXML structure.
- `previous_segment_id` / `next_segment_id`
  Conservative context anchors for later context-building and audit.
- `previous_block_id` / `next_block_id`
  Neighboring block references in extraction order.
- `is_translatable`
  `false` when a segment contains only protected items and no translatable candidate text.
- `requires_review`
  `true` when normalization was not fully safe, for example ambiguous code-like text.
- `notes` / `warnings`
  Human-readable audit hints for later QA and manual review.

## Token Shape

Each inline placeholder is serialized as a `Token` record.

Important fields:

- `token_id`
  Deterministic identifier derived from `doc_id + part_name + block_id + token kind + anchor paths + local sequence`.
- `kind`
  Current supported token kinds:
  - `protected_identifier`
  - `abbreviation`
  - `hyperlink_start`
  - `hyperlink_end`
  - `bookmark_start`
  - `bookmark_end`
  - `field_begin`
  - `field_separator`
  - `field_end`
  - `line_break`
  - `tab`
- `placeholder`
  Deterministic per-segment placeholder such as `{{HYPERLINK_START_0001}}`.
- `source_text`
  Original visible text for protected text tokens, or control text such as `\n` / `\t` for flow tokens.
- `source_item_ids`
  Extraction-item references that the token spans or protects.
- `anchor_xml_paths`
  Exact OOXML node paths for the inline structure boundary or protected text node.
- `metadata`
  Structured boundary metadata such as bookmark IDs, hyperlink relationship IDs, or field boundary type.

## How Tokens Map Back To OOXML

The mapping back to original OOXML is intentionally explicit:

- `Segment.block_xml_path` resolves the original paragraph-level source block.
- `Segment.source_item_ids` preserves the ordered visible text nodes that fed the segment.
- `Token.anchor_xml_paths` identifies the exact OOXML boundary nodes or protected `w:t` nodes inside that block.
- `Token.source_item_ids` links placeholders back to extracted visible-text nodes when the token represents protected inline text.

This means later reinsertion can re-open the original immutable package snapshot, resolve the block by `block_xml_path`, and then rebuild translated runs while preserving bookmarks, hyperlinks, fields, tabs, and line breaks at their original XML locations.

## Current Guarantees

- No logical segment crosses OOXML paragraph boundaries in this phase.
- Styling boundaries do not create translation splits by themselves.
- Hyperlink, bookmark, field, line-break, and tab boundaries are preserved as explicit placeholders instead of being flattened away.
- Protected standalone identifiers and abbreviations are never rewritten into normal source text for translation.
- Ambiguous normalization cases are flagged for review instead of guessed.

## Current Risks And Missing Pieces

This phase is intentionally conservative and still incomplete:

- sentence-level splitting inside a paragraph is not implemented yet
- mixed strings do not yet receive fine-grained protected-token substitution
- text boxes, comments, and content controls are not yet segmented
- field semantics are preserved as boundaries, not yet interpreted semantically
- reinsertion validation against translated output is not implemented yet

The next stage should build context metadata on top of these `Segment` records without changing their structural traceability.
