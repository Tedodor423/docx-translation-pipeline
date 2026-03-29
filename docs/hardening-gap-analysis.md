# Hardening And Gap Analysis

This note summarizes the current operational support envelope of the DOCX translation pipeline after the focused hardening pass.

## Highest-Risk Gaps

- Hidden text was previously at risk of being treated as visible source text. The extractor now skips runs marked with `w:vanish`, `w:webHidden`, or `w:specVanish`.
- Highlighted text color semantics are still not modeled as translation logic, but highlighted runs are now surfaced in segment metadata and translation warnings so they can be manually reviewed.
- Protected strings matched in mixed text were previously advisory only. Translation validation now fails the segment if those protected strings disappear from provider output.
- Reinsertion previously trusted modified XML and rebuilt ZIP output too easily. The rebuilt stage now reparses modified XML, checks that root tags stay stable, and runs ZIP integrity verification on the rebuilt package.
- Translation-to-document provenance was weak. When translation payloads carry a `doc_id`, reinsertion now refuses to write those translations into a different source package.

## Support Matrix

| Feature | Status | Notes |
| --- | --- | --- |
| Plain paragraphs | Fully supported | Safe for standard visible paragraph text in supported parts when reinsertion does not need to redistribute across mixed-style runs. |
| Tables | Fully supported | Table-cell paragraphs are extracted, segmented, translated, and reinserted with the same block-level safeguards as body paragraphs. |
| Headers / footers | Fully supported | Supported when text is represented as normal visible paragraph content in header/footer parts. |
| Footnotes / endnotes | Fully supported | Supported for normal visible paragraph content in `word/footnotes.xml` and `word/endnotes.xml`. |
| Hyperlinks | Partially supported | Visible hyperlink text and boundary machinery are preserved via tokens, but complex hyperlink text spanning mixed styling may be flagged for review. |
| Bookmarks | Partially supported | Boundary tokens preserve bookmark placement, but overlapping or unusual bookmark layouts still rely on manual inspection. |
| Field-like structures | Partially supported | Field begin / separator / end boundaries are preserved and visible field results can be translated, but advanced field semantics are not interpreted. |
| Text boxes | Unsupported | `w:txbxContent` is intentionally skipped during extraction. |
| Shape text | Unsupported | Shape text is not extracted or reinserted yet. |
| Comments | Unsupported | Comments are discovered at package level but not extracted, translated, or reinserted. |
| Image-contained text | Unsupported | No OCR or image text extraction is implemented. |
| Highlighted text semantics | Partially supported | Highlight values are detected and surfaced for manual review, but color meaning is not modeled automatically. |
| Mixed formatting inside runs / across run boundaries | Partially supported | The pipeline preserves structure conservatively; reinsertion refuses cases that would require unsafe redistribution across mixed-style runs. |

## Manual-Inspection Artifacts

Inspect these artifacts after every pilot or production run:

- `03_extract_content/summary.json`
  Confirm skipped unsupported contexts, non-visible text counts, and extracted-part counts look plausible.
- `04_segment_protect/summary.json`
  Review token counts, review-segment counts, and block-level notes about ambiguous identifiers.
- `05_build_context/contexts.jsonl`
  Spot-check terminology matches, protected-string matches, and warnings on highlighted or risky segments.
- `06_translate/result.json`
  Review `needs_review`, token-validation issues, terminology issues, and protected-string validation failures.
- `07_reinsert/report.json`
  Review updated parts, unused translation segment IDs, reason counts, and any provenance mismatch handling.
- `07_reinsert/attention_segments.jsonl`
  Treat this as the primary manual-review queue. It contains skipped and review-flagged segments that were not safely reinserted.

## Pilot-Run Checklist

1. Run the pipeline on a short but structurally representative slice of the manual first, not on the full 450-page source.
2. Inspect `03_extract_content/summary.json` to confirm that unsupported-context skips are expected rather than surprising.
3. Inspect `04_segment_protect/summary.json` and sample `segments.jsonl` rows to confirm placeholder behavior around hyperlinks, bookmarks, fields, tabs, and line breaks.
4. Inspect `05_build_context/contexts.jsonl` to confirm glossary hits and protected strings are surfacing as expected.
5. Inspect `06_translate/result.json` for any segment with `needs_review=true` or error-severity issues before reinsertion.
6. After reinsertion, inspect `07_reinsert/report.json` and `07_reinsert/attention_segments.jsonl` before opening the rebuilt DOCX in Word.
7. Open the rebuilt DOCX in Word and manually check:
   - internal cross-references
   - hyperlink behavior
   - bookmarked regions
   - tables with translated content
   - headers / footers
   - a sample of footnotes / endnotes
8. Compare a few high-risk pages visually against the original:
   - mixed formatting
   - highlighted text
   - code-heavy panels
   - cross-reference-rich sections
9. Do not promote a run if `attention_segments.jsonl` still contains unresolved segments in safety-critical content.

## Safe-Use Recommendations For A 450-Page Railway Manual

- Use stable, versioned terminology resources before the first full run.
- Prefer running in batches by chapter or subsystem during the pilot phase so manual review remains tractable.
- Treat highlighted text, code-heavy panels, field-rich pages, and dense cross-reference sections as mandatory human-review zones.
- Keep the original DOCX immutable and archive every stage artifact set per run.
- Do not bypass review when:
  - protected strings disappeared from translations
  - reinsertion skipped a segment
  - a segment was marked ambiguous earlier in the pipeline
  - a rebuilt DOCX changed many parts unexpectedly

## Known Operational Limits

- The pipeline is still conservative by design. It prefers skipping risky cases over forcing reinsertion.
- There is still no dedicated stage-8 structural QA pass yet, so stage 7 performs only focused integrity checks.
- Text boxes, comments, shape text, and image-contained text remain outside the current safe envelope.
