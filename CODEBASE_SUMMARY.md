# DOCX Translation Pipeline Codebase Summary

## Overview

This repository implements a staged DOCX translation pipeline for complex railway documentation. The design goal is not generic text translation. It is a structure-preserving OOXML workflow that aims to change only visible translatable text while keeping the DOCX package, XML structure, references, and non-text mechanisms intact.

The pipeline is organized around durable JSON artifacts between stages. That makes the system easier to inspect, rerun, resume, and audit. Each stage reads specific upstream artifacts, writes its own outputs, and can be run independently when the required dependencies already exist in the working directory.

The strongest currently implemented path is:

1. inspect and load the DOCX package
2. discover relevant OOXML parts
3. extract visible candidate text nodes
4. build logical segments with protected inline tokens
5. build translation context packages
6. run translation request preparation plus validated mock or dry-run translation handling
7. reinsert translated visible text into supported OOXML structures
8. run QA and validation checks

The pipeline now implements all declared stages through `export`. The final stage promotes the rebuilt reinsertion DOCX into a release-candidate output path and writes an explicit export report, while still surfacing current support limits and QA blocking state.

## What The Codebase Does Today

The codebase currently supports:

- direct DOCX ZIP package inspection and OOXML part discovery
- namespace-aware XML parsing with `lxml`
- extraction of visible text candidates from supported document parts
- conservative classification of protected versus translatable content
- logical block-level segmentation with inline placeholder tokens
- terminology and context package construction
- pluggable translation-provider request building
- strict JSON parsing and validation of translation outputs
- deterministic, conservative reinsertion into supported OOXML blocks
- post-rebuild QA reporting
- resumable orchestration with checkpoint artifacts

The codebase does not yet support every document feature that may appear in a complex manual. Unsupported or partially supported areas are listed later in this document and should be treated seriously before running on a large production manual.

## High-Level Architecture

The project uses a `src/` layout and separates responsibilities into focused modules:

- `core/`
  - shared enums, namespace constants, and common types
- `models/`
  - durable Pydantic models for config, extracted nodes, segments, translations, reinsertion reports, QA, and workflow artifacts
- `ooxml/`
  - low-level XML and OOXML traversal helpers
- `package/`
  - DOCX ZIP loading, relationship parsing, and part discovery
- `text/`
  - extraction, token protection, segmentation, terminology/context building, and reinsertion
- `providers/`
  - translation-provider abstraction, prompt builder, request batching, response parsing, and transport interfaces
- `qa/`
  - QA and validation checks over artifacts and rebuilt DOCX output
- `stages/`
  - one stage wrapper per pipeline step
- `storage/`
  - JSON and JSONL artifact IO plus run manifest helpers
- `orchestration/`
  - stage registry, checkpointing, and resumable pipeline execution
- `cli.py`
  - operator-facing command-line interface

## Stage-By-Stage Summary

### 1. Load and Inspect

Files:

- `package/loader.py`
- `stages/load_package.py`

Responsibilities:

- open the source DOCX as a ZIP package
- preserve the original package bytes
- enumerate entries
- parse `[Content_Types].xml`
- compute deterministic document and part metadata

Artifacts:

- source package snapshot
- package manifest

### 2. Discover Parts

Files:

- `package/discovery.py`
- `package/relationships.py`
- `ooxml/paths.py`
- `stages/discover_parts.py`

Responsibilities:

- identify relevant OOXML parts
- classify parts by role
- capture XML root tag and relationship metadata

Guaranteed minimum text-bearing discovery currently includes:

- `word/document.xml`
- `word/header*.xml`
- `word/footer*.xml`
- `word/footnotes.xml`
- `word/endnotes.xml`
- `word/comments.xml`

Comments are discoverable, but they are not yet part of the supported translation flow.

### 3. Extract Candidate Text Nodes

Files:

- `text/extraction.py`
- `text/classification.py`
- `ooxml/traversal.py`
- `stages/extract_content.py`

Responsibilities:

- walk supported parts and find visible `w:t` nodes
- skip non-visible or unsupported content conservatively
- emit one extraction record per visible text node
- attach stable XML locator data for later mapping

Each candidate node stores:

- a deterministic item ID
- the part name and part role
- a stable anchor and XML path
- raw and normalized text
- local metadata such as paragraph path, table context, hyperlink context, and highlight presence
- a conservative translatability classification

This stage is intentionally low-level. It does not perform translation segmentation.

### 4. Segment and Protect

Files:

- `text/segmentation.py`
- `text/protection.py`
- `stages/segment_protect.py`

Responsibilities:

- group extracted nodes into logical block-level translation units
- preserve structural inline boundaries with tokens
- track ordered source items for later reinsertion

Currently supported token/protection categories include:

- protected standalone identifiers and abbreviations
- hyperlink boundaries
- bookmark boundaries
- field begin or separator or end markers
- visible line breaks
- visible tabs

This stage is intentionally conservative. If normalization would be unsafe, the segment is flagged for review instead of guessed.

### 5. Build Context

Files:

- `text/terminology.py`
- `text/context.py`
- `stages/build_context.py`

Responsibilities:

- load terminology resources from JSON or tabular formats
- load protected-term and abbreviation resources
- match relevant entries against segments
- produce translation-ready context packages

Each context package can include:

- source text with preserved tokens
- neighboring segment text
- chapter or section hints when heuristically available
- matched terminology
- protected strings
- per-segment translation instructions
- warnings and review signals

### 6. Translate

Files:

- `providers/base.py`
- `providers/prompting.py`
- `providers/requests.py`
- `providers/parsing.py`
- `providers/tokens.py`
- `providers/json_llm.py`
- `providers/transport.py`
- `stages/translate.py`

Responsibilities:

- build deterministic provider request batches
- render system and user prompts
- parse strict JSON responses
- validate token preservation and other result invariants
- produce machine-readable translation artifacts

Important current limitation:

The translation layer now supports three execution modes:

- dry run
- static or mock response transport
- live OpenAI-compatible chat-completions transport

The transport interface remains pluggable. Only the OpenAI-compatible HTTP shape is implemented today, so additional backends still need their own transport adapters.

### 7. Reinsert and Rebuild

Files:

- `text/reinsertion.py`
- `stages/reinsert.py`

Responsibilities:

- map `TranslationResult` items back to their source segments
- reconstruct visible text from translated text plus protected tokens
- write translated visible text back into the original OOXML blocks
- rebuild a DOCX package by updating only the modified XML parts

Reinsertion is currently block-level and intentionally conservative. It preserves structure by refusing unsupported redistribution cases rather than forcing them through.

### 8. Validate and QA

Files:

- `qa/validator.py`
- `stages/validate.py`

Responsibilities:

- check segment parity and mapping completeness
- verify protected placeholder integrity
- run terminology and protected-string checks
- compare numeric content
- inspect package and XML validity
- aggregate needs-review results
- write machine-readable and human-readable QA outputs

This stage does not claim to validate runtime behavior such as hyperlink clickability inside Word. It validates only what is actually inspected.

### 9. Export

Files:

- `stages/export.py`
- `package/exporter.py`

Responsibilities:

- finalize the rebuilt DOCX from reinsertion outputs
- preserve the rebuilt package as-is while promoting it to the configured output path
- emit an explicit export report with modified-part and untouched-part counts
- surface QA blocking state and current support warnings in the final artifact trail

The export stage does not broaden feature support on its own. It finalizes the output produced by the conservative reinsertion and QA stages.

## Core Data Model Families

The models are centered in `models/` and used across the whole pipeline.

### Package and Extraction Models

- `PackagePart`
  - metadata for each ZIP entry and OOXML part
- `TextAnchor`
  - stable locator data for a specific visible text location
- `CandidateTextNode`
  - one visible extracted text node plus metadata and classification

### Segmentation Models

- `Token`
  - protected placeholder metadata and source mapping
- `Segment`
  - logical translation unit with source-item references and token registry

### Translation Models

- terminology and protected-term resource models
- translation context package models
- provider request and response models
- `TranslationResult` items with issues and review flags

### Reinsertion and QA Models

- reinsertion action and report models
- `QAIssue`
- `QAReport`

### Workflow Models

- per-stage artifact models
- stage checkpoint models
- `RunManifest`

These models are intentionally JSON-serializable so the pipeline can persist and reload intermediate state between stages.

## Artifact and Checkpoint Design

The project uses durable artifacts under a working directory, typically:

```text
work/
├─ documents/
│  └─ {doc_id}/
│     ├─ 01_load_package/
│     ├─ 02_discover_parts/
│     ├─ 03_extract_content/
│     ├─ 04_segment_protect/
│     ├─ 05_build_context/
│     ├─ 06_translate/
│     ├─ 07_reinsert/
│     └─ 08_validate/
└─ runs/
   └─ {run_id}/
```

Stage outputs are stored as JSON or JSONL plus companion manifests. Run manifests track stage status so the orchestrator can resume without recomputing completed steps.

This is one of the most important production-oriented properties of the codebase:

- each stage is inspectable
- reruns can reuse prior artifacts
- later-stage commands can load existing dependencies
- failures leave an auditable trail

## Orchestration and CLI

The orchestration layer lives in `orchestration/` and is exposed through `cli.py`.

Main commands include:

- `list-stages`
- `inspect-docx`
- `list-parts`
- `extract-nodes`
- `segment-text`
- `build-payloads`
- `translate-segments`
- `rebuild-docx`
- `qa-report`
- `run`
- `stage`
- `show-run`

Key behavior:

- `run` executes the pipeline in stage order
- `stage` runs one specific stage with dependency artifact reuse
- `--resume` skips already completed checkpoints when artifacts are available
- `--dry-run` is supported where practical, especially around translation

The default configured workflow can now run through `export`, but release readiness still depends on the QA blocking state captured in the export report.

## Current Support Matrix

### Fully Supported

- plain paragraphs
- tables
- headers and footers
- footnotes and endnotes

### Partially Supported

- hyperlinks
- bookmarks
- field-like structures
- highlighted text semantics
- mixed formatting across runs

### Unsupported

- text boxes
- shape text
- comments
- image-contained text

Unsupported does not necessarily mean the document will crash. It means the pipeline does not yet safely process those feature classes end to end, and manual inspection or exclusion is required.

## Fragile Or High-Risk Areas

The highest-risk area remains reinsertion. The code is intentionally conservative there, but complex documents can still expose edge cases.

Areas that need operator awareness:

- very dense mixed formatting inside one paragraph
- advanced field usage
- overlapping or unusual bookmark layouts
- semantics carried by highlight color
- content not represented in normal `w:t` flows
- unsupported text-bearing containers such as text boxes

The codebase already prefers “skip and review” over “best effort” when a mapping looks unsafe. That is the right bias for complex technical manuals.

## What Needs Manual Review

On real runs, the most important artifacts to inspect are:

- extraction summaries
- segmentation summaries
- translation result issues and review flags
- reinsertion action logs and review queues
- QA reports

In practical terms, the operator should inspect at minimum:

- `03_extract_content/summary.json`
- `04_segment_protect/summary.json`
- `06_translate/result.json`
- `07_reinsert/report.json`
- `07_reinsert/attention_segments.jsonl`
- `08_validate/qa_report.json`
- `08_validate/summary.txt`

## Extension Points

The codebase was designed to be extended without rewriting everything.

Examples:

- add more OOXML feature support by extending `ooxml/` and `text/`
- add a real provider transport in `providers/transport.py`
- expand terminology loaders with additional formats
- tighten QA by adding more checks in `qa/validator.py`
- tighten acceptance gating further if you want export to hard-block file emission instead of exporting with `release_ready=false`

The separation between stage logic, models, orchestration, and CLI is one of the stronger aspects of the current design.

## Honest Limitations

This repository is a strong prototype and a disciplined pipeline skeleton, but it should not yet be described as fully production-hard for arbitrary DOCX manuals.

The main reasons are:

- only one live backend transport family is implemented today: OpenAI-compatible chat completions
- export exists, but it still depends on the same conservative reinsertion and QA support envelope
- partial rather than comprehensive OOXML feature coverage
- conservative but still incomplete reinsertion support for complex mixed-formatting scenarios
- manual review remains necessary for risky or unsupported structures

## Practical Recommendation

Before using this on a 450-page technical railway manual:

1. run a small pilot on a representative chapter
2. inspect the key intermediate artifacts
3. verify unsupported content categories in the real source document
4. add a real provider transport only after the dry-run and mock flows are stable
5. treat review queues as mandatory, not optional

If used this way, the codebase already gives a solid auditable foundation for a production-oriented DOCX translation workflow.
