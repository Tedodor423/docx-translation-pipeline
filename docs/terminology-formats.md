# Terminology, Protected-Term, And Abbreviation Formats

The context-building layer accepts conservative, auditable resource formats.

Supported file types:

- glossary files: `.json`, `.csv`, `.tsv`
- protected-term files: `.json`, `.csv`, `.tsv`
- abbreviation files: `.json`, `.csv`, `.tsv`

## Glossary Format

Required fields:

- `source` or `source_term`
- `target` or `target_term`

Optional fields:

- `note` or `notes`
- `forbidden_alternatives`
- `case_sensitive`

### JSON example

```json
{
  "entries": [
    {
      "source": "trakční měnič",
      "target": "тягов преобразувател",
      "note": "Use established traction terminology.",
      "forbidden_alternatives": ["тракционен преобразувател"],
      "case_sensitive": false
    }
  ]
}
```

### TSV example

```tsv
source	target	notes	forbidden_alternatives	case_sensitive
hlavní vypínač	главен прекъсвач	Use standard electrical terminology.	главен изключвател	false
```

`forbidden_alternatives` may be a JSON list in JSON files, or a `|` / `;` separated string in CSV/TSV files.

## Protected-Term Format

Protected-term resources are for strings that must remain unchanged.

Two shapes are supported:

- exact terms
- regex patterns

Required fields:

- `term` for exact matching, or `pattern` for regex matching
- `preserve_reason`

Optional fields:

- `match_kind` or `kind`
- `note` or `notes`
- `case_sensitive`

### JSON example

```json
{
  "patterns": [
    {
      "name": "device_code",
      "pattern": "(?<!\\w)-[A-Z]\\d{1,4}\\b",
      "kind": "regex",
      "preserve_reason": "Device and item codes must remain unchanged."
    }
  ]
}
```

### TSV example

```tsv
term	preserve_reason	notes	case_sensitive
HV13.1	Project car designations must remain unchanged.	Exact project designation.	true
```

Note:

- if a JSON protected-term row is marked `kind = "exact"` but the `pattern` field looks like a regex, the loader interprets it as regex conservatively and records that heuristic in summary notes

## Abbreviation Format

Abbreviation files support two cases:

- immutable abbreviations that must remain unchanged
- document-specific abbreviations with an explicit Bulgarian equivalent

Required fields:

- `source` or `source_term`

Optional fields:

- `target` or `target_term`
- `preserve`
- `note` or `notes`
- `case_sensitive`

Behavior:

- if `preserve = true`, the abbreviation is treated as protected and must remain unchanged
- if `preserve = false` and `target` is provided, the abbreviation is exposed as a terminology-style mapping for the segment context

### CSV example

```csv
source,target,preserve,notes,case_sensitive
ETCS,ETCS,true,International abbreviation remains unchanged.,true
AB12,АБ12,false,Document-specific abbreviation mapping.,true
```

## Built-In Protected Defaults

The loader always seeds a conservative built-in registry for these categories:

- project designations like `HV13.1`, `HV11.1`, `VV12.1`, `VV11.1`
- device/item codes like `-B750`, `-S105`, `-A209`, `-U5`
- screen labels like `P001`, `P002`
- immutable international abbreviations like `AC`, `DC`, `Wi-Fi`, `CAN`, `ADD`, `ETCS`, `GPS`, `HVAC`

User-provided files are layered on top of those defaults.
