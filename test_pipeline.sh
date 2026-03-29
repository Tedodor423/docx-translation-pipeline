#!/usr/bin/env bash
set -euo pipefail

# Set the DOCX file you want to test here.
DOCX_PATH=""

# Optional overrides.
PYTHON_BIN="python"
RUN_ID="manual-test-$(date +%Y%m%d-%H%M%S)"
WORK_SUBDIR="work/manual-test"
OUTPUT_SUBDIR="output/manual-test"
DRY_RUN="true"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$SCRIPT_DIR"
TMP_DIR="$PROJECT_ROOT/.tmp/manual-test"
CONFIG_PATH="$TMP_DIR/pipeline.generated.toml"

normalize_path() {
  local input_path="$1"
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -am "$input_path"
    return
  fi
  "$PYTHON_BIN" -c "from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve().as_posix())" "$input_path"
}

if [[ -z "$DOCX_PATH" ]]; then
  echo "Set DOCX_PATH at the top of test_pipeline.sh before running it."
  exit 1
fi

mkdir -p "$TMP_DIR"

DOCX_PATH_NATIVE="$(normalize_path "$DOCX_PATH")"
PROJECT_ROOT_NATIVE="$(normalize_path "$PROJECT_ROOT")"
WORK_DIR_NATIVE="$(normalize_path "$PROJECT_ROOT/$WORK_SUBDIR")"
OUTPUT_DIR_NATIVE="$(normalize_path "$PROJECT_ROOT/$OUTPUT_SUBDIR")"

if [[ ! -f "$DOCX_PATH" && ! -f "$DOCX_PATH_NATIVE" ]]; then
  echo "DOCX file not found: $DOCX_PATH"
  exit 1
fi

cat > "$CONFIG_PATH" <<EOF
[project]
name = "manual-test"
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
dry_run = true
transport = "unconfigured"
batch_size = 20
max_retries = 2

[protection]
patterns_file = "$PROJECT_ROOT_NATIVE/config/protected_patterns.example.json"
protected_terms_files = ["$PROJECT_ROOT_NATIVE/config/protected_terms.example.tsv"]

[terminology]
glossary_file = "$PROJECT_ROOT_NATIVE/config/terminology.example.json"
abbreviation_files = ["$PROJECT_ROOT_NATIVE/config/abbreviations.example.csv"]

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
]
allow_resume = true
write_checkpoints = true
EOF

export PYTHONPATH="$PROJECT_ROOT/src"

echo "Using DOCX: $DOCX_PATH_NATIVE"
echo "Generated config: $CONFIG_PATH"
echo "Working dir: $WORK_DIR_NATIVE"
echo "Output dir: $OUTPUT_DIR_NATIVE"
echo

"$PYTHON_BIN" -m docx_translation_pipeline validate-config --config "$CONFIG_PATH"

RUN_CMD=(
  "$PYTHON_BIN"
  -m
  docx_translation_pipeline
  run
  --config
  "$CONFIG_PATH"
  --run-id
  "$RUN_ID"
)

if [[ "$DRY_RUN" == "true" ]]; then
  RUN_CMD+=(--dry-run)
fi

"${RUN_CMD[@]}"

echo
echo "Finished."
echo "Run ID: $RUN_ID"
echo "Run manifest: $WORK_DIR_NATIVE/runs/$RUN_ID/run_manifest.json"
echo "Document artifacts: $WORK_DIR_NATIVE/documents/"
