# Review Retry Pass

The bounded review-retry pass runs inside the existing reinsertion stage.

It does not change extraction, segmentation, or structural support boundaries.

## Retry Selection Rule

Only segments already classified as:

- `outcome_status = review_required`
- `recommended_action = retry_automatic`

are retried.

The retry pass does **not** retry:

- `hard_blocked_structural`
- `hard_blocked_token_integrity`
- `non_translatable`
- `unsupported`

## Retry Flow

1. The normal reinsertion outcome report is built.
2. Retry candidates are selected from that report.
3. A bounded retry request is built for only those segments.
4. The existing translation provider path is called again.
5. Existing translation validation runs again on the retry output.
6. Reinsertion is rerun from the original package using the merged translation results.
7. Final outcome artifacts are rewritten.

## Final Artifact Locations

Under `07_reinsert/` the stage now writes:

- `segment_outcomes.json`
- `segment_review_table.csv`
- `retry_attempts.jsonl` when retries were attempted
- `retry_report.json` when retries were attempted

Recovered segments are explicitly marked with:

- `outcome_status = recovered_after_retry`
