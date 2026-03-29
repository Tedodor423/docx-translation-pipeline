#!/usr/bin/env bash
set -euo pipefail

# Set the DOCX file you want to pilot here.
DOCX_PATH="D:\Nextcloud\documents\25-29_ox\5_projects\lokomotiva_18Ev2\dokumenty\test_doc.docx"

# Pilot defaults.
PYTHON_BIN="python"
PILOT_ID="pilot-$(date +%Y%m%d-%H%M%S)"
DRY_RUN="true"
TO_STAGE="export"
SEGMENT_OFFSET="0"
SEGMENT_LIMIT=""
WORK_ROOT=""
OUTPUT_ROOT="D:\Nextcloud\documents\25-29_ox\5_projects\lokomotiva_18Ev2\dokumenty"

# Optional narrow filters. Leave empty to process the normal supported scope.
PART_NAME=""
PART_ROLE=""
SEGMENT_ID=""

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$SCRIPT_DIR"
TMP_DIR="$PROJECT_ROOT/.tmp/pilot-run/$PILOT_ID"
CONFIG_PATH="$TMP_DIR/pilot.generated.toml"
ENV_FILE="$PROJECT_ROOT/.env"
WORKSPACE_ROOT="$(cd -- "$PROJECT_ROOT/.." && pwd)"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

# Provider settings for live runs. These are ignored when DRY_RUN="true".
PROVIDER_TRANSPORT="${PROVIDER_TRANSPORT:-openai_compatible}"
MODEL_NAME="${MODEL_NAME:-}"
API_BASE_URL="${API_BASE_URL:-https://api.openai.com/v1}"
ENDPOINT_PATH="${ENDPOINT_PATH:-/chat/completions}"
API_KEY_ENV_VAR="${API_KEY_ENV_VAR:-OPENAI_API_KEY}"
BATCH_SIZE="${BATCH_SIZE:-5}"
TIMEOUT_SECONDS="${TIMEOUT_SECONDS:-180.0}"
MAX_RETRIES="${MAX_RETRIES:-2}"
MAX_REVIEW_RETRIES="${MAX_REVIEW_RETRIES:-2}"
TEMPERATURE="${TEMPERATURE:-}"
UNSAFE_DISABLE_REVIEW_FILTERS="${UNSAFE_DISABLE_REVIEW_FILTERS:-true}"
UNSAFE_ALLOW_NON_TRANSLATABLE_REPLACEMENT="${UNSAFE_ALLOW_NON_TRANSLATABLE_REPLACEMENT:-true}"
UNSAFE_ALLOW_MIXED_FORMATTING_REPLACEMENT="${UNSAFE_ALLOW_MIXED_FORMATTING_REPLACEMENT:-true}"
UNSAFE_IGNORE_REPORTED_TOKEN_MISMATCH="${UNSAFE_IGNORE_REPORTED_TOKEN_MISMATCH:-true}"
TERMBASE_PATH="${TERMBASE_PATH:-$WORKSPACE_ROOT/termbase.csv}"
TRANSLATION_NOTES_PATH="${TRANSLATION_NOTES_PATH:-$WORKSPACE_ROOT/translating_conventions.txt}"
ANNOTATION_PATH="${ANNOTATION_PATH:-$WORKSPACE_ROOT/annotation.txt}"

normalize_path() {
  local input_path="$1"
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -am "$input_path"
    return
  fi
  "$PYTHON_BIN" -c "from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve().as_posix())" "$input_path"
}

bool_literal() {
  local value="${1,,}"
  if [[ "$value" == "true" ]]; then
    printf "true"
  else
    printf "false"
  fi
}

if [[ -z "$DOCX_PATH" ]]; then
  echo "Set DOCX_PATH at the top of pilot_run.sh before running it."
  exit 1
fi

mkdir -p "$TMP_DIR"

DOCX_PATH_NATIVE="$(normalize_path "$DOCX_PATH")"
PROJECT_ROOT_NATIVE="$(normalize_path "$PROJECT_ROOT")"
WORK_ROOT_RESOLVED="${WORK_ROOT:-$PROJECT_ROOT/work}"
OUTPUT_ROOT_RESOLVED="${OUTPUT_ROOT:-$PROJECT_ROOT/output}"
WORK_DIR_NATIVE="$(normalize_path "$WORK_ROOT_RESOLVED")"
OUTPUT_DIR_NATIVE="$(normalize_path "$OUTPUT_ROOT_RESOLVED")"
TERMBASE_PATH_NATIVE=""
TRANSLATION_NOTES_PATH_NATIVE=""
ANNOTATION_PATH_NATIVE=""

if [[ -f "$TERMBASE_PATH" ]]; then
  TERMBASE_PATH_NATIVE="$(normalize_path "$TERMBASE_PATH")"
fi

if [[ -f "$TRANSLATION_NOTES_PATH" ]]; then
  TRANSLATION_NOTES_PATH_NATIVE="$(normalize_path "$TRANSLATION_NOTES_PATH")"
fi

if [[ -f "$ANNOTATION_PATH" ]]; then
  ANNOTATION_PATH_NATIVE="$(normalize_path "$ANNOTATION_PATH")"
fi

if [[ ! -f "$DOCX_PATH" && ! -f "$DOCX_PATH_NATIVE" ]]; then
  echo "DOCX file not found: $DOCX_PATH"
  exit 1
fi

if [[ "${DRY_RUN,,}" != "true" && "$PROVIDER_TRANSPORT" == "openai_compatible" ]]; then
  if [[ -z "${!API_KEY_ENV_VAR:-}" ]]; then
    echo "Live mode requires the environment variable $API_KEY_ENV_VAR to be set."
    exit 1
  fi
  if [[ -z "$MODEL_NAME" ]]; then
    echo "Live mode requires MODEL_NAME to be set at the top of pilot_run.sh or in the environment."
    exit 1
  fi
fi

TEMPERATURE_LINE=""
if [[ -n "$TEMPERATURE" ]]; then
  TEMPERATURE_LINE="temperature = $TEMPERATURE"
fi

cat > "$CONFIG_PATH" <<EOF
[project]
name = "pilot-run"
source_language = "cs"
target_language = "bg"

[paths]
source_docx = "$DOCX_PATH_NATIVE"
working_dir = "$WORK_DIR_NATIVE"
output_dir = "$OUTPUT_DIR_NATIVE"

[artifacts]
layout = "hybrid"
reuse_existing = true

[logging]
level = "INFO"
json = false

[provider]
kind = "llm_json"
dry_run = $(bool_literal "$DRY_RUN")
transport = "$PROVIDER_TRANSPORT"
model_name = "$MODEL_NAME"
api_base_url = "$API_BASE_URL"
endpoint_path = "$ENDPOINT_PATH"
api_key_env_var = "$API_KEY_ENV_VAR"
timeout_seconds = $TIMEOUT_SECONDS
batch_size = $BATCH_SIZE
max_retries = $MAX_RETRIES
max_review_retries = $MAX_REVIEW_RETRIES
$TEMPERATURE_LINE

[provider.options]
use_json_mode = true
use_json_schema = true

[protection]
patterns_file = "$PROJECT_ROOT_NATIVE/config/protected_patterns.example.json"
protected_terms_files = ["$PROJECT_ROOT_NATIVE/config/protected_terms.example.tsv"]

[terminology]
glossary_file = "${TERMBASE_PATH_NATIVE:-$PROJECT_ROOT_NATIVE/config/terminology.example.json}"
abbreviation_files = ["$PROJECT_ROOT_NATIVE/config/abbreviations.example.csv"]
translation_notes_files = [$( [[ -n "$TRANSLATION_NOTES_PATH_NATIVE" ]] && printf '"%s"' "$TRANSLATION_NOTES_PATH_NATIVE" )$( [[ -n "$TRANSLATION_NOTES_PATH_NATIVE" && -n "$ANNOTATION_PATH_NATIVE" ]] && printf ', ' )$( [[ -n "$ANNOTATION_PATH_NATIVE" ]] && printf '"%s"' "$ANNOTATION_PATH_NATIVE" )]

[reinsert]
unsafe_disable_review_filters = $(bool_literal "$UNSAFE_DISABLE_REVIEW_FILTERS")
unsafe_allow_non_translatable_replacement = $(bool_literal "$UNSAFE_ALLOW_NON_TRANSLATABLE_REPLACEMENT")
unsafe_allow_mixed_formatting_replacement = $(bool_literal "$UNSAFE_ALLOW_MIXED_FORMATTING_REPLACEMENT")
unsafe_ignore_reported_token_mismatch = $(bool_literal "$UNSAFE_IGNORE_REPORTED_TOKEN_MISMATCH")

[qa]
fail_on_error = true

[stages]
enabled = [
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
EOF

export PYTHONPATH="$PROJECT_ROOT/src"

echo "Using DOCX: $DOCX_PATH_NATIVE"
echo "Pilot ID: $PILOT_ID"
echo "Generated config: $CONFIG_PATH"
echo "Pilot work root: $WORK_DIR_NATIVE/pilots/$PILOT_ID"
echo "Pilot output root: $OUTPUT_DIR_NATIVE/pilots/$PILOT_ID"
if [[ -n "$TERMBASE_PATH_NATIVE" ]]; then
  echo "Glossary source: $TERMBASE_PATH_NATIVE"
fi
if [[ -n "$TRANSLATION_NOTES_PATH_NATIVE" ]]; then
  echo "Translation notes: $TRANSLATION_NOTES_PATH_NATIVE"
fi
if [[ -n "$ANNOTATION_PATH_NATIVE" ]]; then
  echo "Annotation glossary notes: $ANNOTATION_PATH_NATIVE"
fi
echo "Unsafe relaxed reinsertion filters: $(bool_literal "$UNSAFE_DISABLE_REVIEW_FILTERS")"
echo "Unsafe non-translatable replacement: $(bool_literal "$UNSAFE_ALLOW_NON_TRANSLATABLE_REPLACEMENT")"
echo "Unsafe mixed-formatting replacement: $(bool_literal "$UNSAFE_ALLOW_MIXED_FORMATTING_REPLACEMENT")"
echo "Unsafe ignore reported token mismatch: $(bool_literal "$UNSAFE_IGNORE_REPORTED_TOKEN_MISMATCH")"
if [[ -f "$ENV_FILE" ]]; then
  echo "Loaded environment from: $ENV_FILE"
fi
echo

"$PYTHON_BIN" -m docx_translation_pipeline validate-config --config "$CONFIG_PATH"

RUN_CMD=(
  "$PYTHON_BIN"
  -m
  docx_translation_pipeline
  pilot-run
  --config
  "$CONFIG_PATH"
  --pilot-id
  "$PILOT_ID"
  --segment-offset
  "$SEGMENT_OFFSET"
  --to-stage
  "$TO_STAGE"
)

if [[ -n "$SEGMENT_LIMIT" ]]; then
  RUN_CMD+=(--segment-limit "$SEGMENT_LIMIT")
fi

if [[ -n "$PART_NAME" ]]; then
  RUN_CMD+=(--part-name "$PART_NAME")
fi

if [[ -n "$PART_ROLE" ]]; then
  RUN_CMD+=(--part-role "$PART_ROLE")
fi

if [[ -n "$SEGMENT_ID" ]]; then
  RUN_CMD+=(--segment-id "$SEGMENT_ID")
fi

if [[ "${DRY_RUN,,}" == "true" ]]; then
  RUN_CMD+=(--dry-run)
fi

"${RUN_CMD[@]}"

echo
echo "Finished."
echo "Pilot summary: $WORK_DIR_NATIVE/pilots/$PILOT_ID/pilot_summary.json"
echo "Review checklist: $WORK_DIR_NATIVE/pilots/$PILOT_ID/pilot_review_checklist.txt"
echo "Final pilot DOCX: $OUTPUT_DIR_NATIVE/pilots/$PILOT_ID/$(basename "${DOCX_PATH%.*}").bg.pilot.docx"
echo
echo "Executive summary:"
"$PYTHON_BIN" -c '
import json
import sys
from pathlib import Path

summary_path = Path(sys.argv[1])
if not summary_path.exists():
    print("  pilot_summary.json not found.")
    raise SystemExit(0)

summary = json.loads(summary_path.read_text(encoding="utf-8"))
logical = int(summary.get("logical_segment_count", 0) or 0)
translated = int(summary.get("translated_segment_count", 0) or 0)
initial_problematic = int(summary.get("initial_problematic_count", 0) or 0)
recovered = int(summary.get("recovered_after_retry_count", 0) or 0)
unresolved = int(summary.get("unresolved_after_retry_count", 0) or 0)
partial = int(summary.get("partial_support_segment_count", 0) or 0)
unsupported = int(summary.get("unsupported_segment_count", 0) or 0)
reasons = summary.get("segment_reason_code_counts", {}) or {}

print(f"  Logical segments: {logical}")
print(f"  Translated segments: {translated}")
print(f"  Initially problematic: {initial_problematic}")
print(f"  Recovered after retry: {recovered}")
print(f"  Still unresolved after retry: {unresolved}")
print(f"  Partial-support segments: {partial}")
print(f"  Unsupported segments: {unsupported}")

if reasons:
    print("  Top reasons:")
    for code, count in sorted(reasons.items(), key=lambda item: (-item[1], item[0]))[:8]:
        print(f"    - {code}: {count}")
else:
    print("  Top reasons: none")
' "$WORK_DIR_NATIVE/pilots/$PILOT_ID/pilot_summary.json"

echo
echo "Flagged segments (translation_empty, reinsertion_plan_failed):"
"$PYTHON_BIN" -c '
import csv
import sys
from pathlib import Path

review_csv = Path(sys.argv[1])
interesting = {"translation_empty", "reinsertion_plan_failed"}

if not review_csv.exists():
    print("  segment_review_table.csv not found.")
    raise SystemExit(0)

with review_csv.open("r", encoding="utf-8-sig", newline="") as handle:
    rows = [row for row in csv.DictReader(handle) if (row.get("reason_code") or "") in interesting]

if not rows:
    print("  none")
    raise SystemExit(0)

for row in rows:
    segment_id = (row.get("segment_id") or "").strip()
    part_name = (row.get("part_name") or "").strip()
    chapter = (row.get("section_chapter_hint") or "").strip()
    source_text = (row.get("source_text") or "").strip()
    translation_text = (row.get("translation_text") or "").strip()
    status = (row.get("status") or "").strip()
    reason = (row.get("reason_code") or "").strip()

    print(f"  - segment_id: {segment_id}")
    print(f"    part_name: {part_name}")
    if chapter:
        print(f"    section_hint: {chapter}")
    print(f"    status: {status}")
    print(f"    reason: {reason}")
    print(f"    source_text: {source_text}")
    print(f"    translation_text: {translation_text}")
    print()
' "$WORK_DIR_NATIVE/pilots/$PILOT_ID/artifacts/07_reinsert/segment_review_table.csv"
