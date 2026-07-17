# ADR 003: Bounded atomic quarantine persistence

## Decision

Persist quarantine items as canonical schema-v1 JSONL. Validate the full existing file, merge by item
identity, reject conflicts and limits, then fsync a same-directory temporary file before atomic
replacement. Return structured integer metrics without payload descriptions or account references.

## Rationale

Quarantine is evidence of ambiguity and cannot be silently dropped or overwritten. Canonical bytes
make replay and corruption deterministic. Bounded files limit accidental resource exhaustion. Fault
hooks provide reproducible recovery tests at the meaningful pre-replace boundaries.

## Consequences

The adapter is intentionally single-writer and rewrites the bounded file. It does not provide
distributed coordination, authenticated source signatures or production telemetry export. Those
requirements belong in the future transactional adapter.
