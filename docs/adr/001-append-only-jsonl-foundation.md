# ADR 001: append-only logical ledger with atomic file replacement

Status: accepted.

The first milestone uses canonical JSONL because it is inspectable and deterministic. Each append
validates all existing records, applies idempotency rules, writes a sibling temporary file, fsyncs,
then replaces the target. This is safer than direct append after interruption, at the cost of O(n)
writes. A transactional database adapter is required before higher-volume or concurrent use.
