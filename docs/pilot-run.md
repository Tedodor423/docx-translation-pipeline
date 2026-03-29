# Pilot Run Workflow

Pilot mode is intended for a small, real DOCX sample before attempting a full technical manual.

It does not add new feature support. It makes the current pipeline easier to run in a constrained, inspectable way:

- isolated artifact directories under `work/pilots/<pilot_id>/`
- isolated output directories under `output/pilots/<pilot_id>/`
- optional OOXML part scoping
- optional logical-segment subset scoping
- one summary report plus one manual review checklist

## What Pilot Mode Can Scope

Pilot mode currently supports:

- exact part-name filters such as `word/document.xml` or `word/header1.xml`
- part-role filters such as `document`, `header`, `footer`, `footnote`, `endnote`
- exact segment-id filters
- segment offset / limit after segmentation

Pilot mode does not currently support:

- page-range selection
- true chapter-range selection
- selective handling of unsupported OOXML feature classes

## Recommended First Pilot

Start with a DOCX sample that is small but structurally representative:

- at least one body section
- at least one table
- at least one header or footer
- one or two references, bookmarks, or field-like regions if they matter in the real manual
- one highlighted passage if highlighting carries meaning

Use dry-run first:

```bash
python -m docx_translation_pipeline pilot-run \
  --config config/pilot.example.toml \
  --pilot-id sample-dryrun \
  --segment-limit 25 \
  --dry-run \
  --to-stage export
```

If you want to isolate headers only:

```bash
python -m docx_translation_pipeline pilot-run \
  --config config/pilot.example.toml \
  --pilot-id header-check \
  --part-role header \
  --segment-limit 10 \
  --dry-run \
  --to-stage validate
```

If you want a small contiguous logical slice:

```bash
python -m docx_translation_pipeline pilot-run \
  --config config/pilot.example.toml \
  --pilot-id body-slice \
  --part-name word/document.xml \
  --segment-offset 40 \
  --segment-limit 30 \
  --dry-run \
  --to-stage export
```

## Pilot Outputs

Pilot mode writes:

- `work/pilots/<pilot_id>/pilot_summary.json`
- `work/pilots/<pilot_id>/pilot_review_checklist.txt`
- stage artifacts under `work/pilots/<pilot_id>/artifacts/`
- final pilot DOCX under `output/pilots/<pilot_id>/` if the run reaches export

The pilot summary includes:

- extracted node count
- logical segment count
- translated segment count
- skipped segment count
- partial-support segment count
- unsupported segment count
- QA issue counts by severity and code
- export status

## Manual Review After Every Pilot

Always inspect:

- `03_extract_content/summary.json`
- `04_segment_protect/summary.json`
- `06_translate/result.json`
- `07_reinsert/report.json`
- `07_reinsert/attention_segments.jsonl`
- `08_validate/qa_report.json`
- `09_export/export_report.json` if export ran

Then open the rebuilt or exported DOCX in Word and check:

- normal body paragraphs
- tables
- headers and footers
- footnotes or endnotes if present
- hyperlinks, bookmarks, and field-like regions if present
- highlighted passages if color meaning matters
- protected identifiers, codes, panel names, and abbreviations

## Scale-Up Criteria

Do not scale to a larger batch unless all of these are true:

- unsupported segment count is understood and acceptably low
- partial-support segments were manually reviewed and found acceptable
- no blocking QA errors remain unexplained
- the resulting DOCX opens cleanly in Word without repair prompts
- the translated sample preserves required identifiers, codes, labels, and abbreviations
- the operator has reviewed the pilot checklist and artifact reports end to end
