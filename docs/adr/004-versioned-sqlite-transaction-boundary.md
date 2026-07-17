# ADR 004: Versioned SQLite transaction boundary

## Decision

Use Python's standard-library SQLite driver as the first transactional adapter. Store immutable
ledger events and quarantine evidence in one `BEGIN IMMEDIATE` transaction. Gate startup with
`user_version` plus exact table/column contracts. Bind every JSONL migration ID to SHA-256
fingerprints of both source files.

## Rationale

The local JSONL adapters prove canonical encoding and crash-safe replacement but cannot atomically
commit event and quarantine state together. SQLite adds rollback, writer coordination and durable
migration evidence without an external service. Canonical decimal strings avoid binary money
conversion. Deterministic fault seams make each pre-commit boundary reproducible.

## Consequences

SQLite remains a local embedded database. This milestone does not persist journal postings, perform
online schema upgrades, authenticate upstream publishers or claim production banking readiness.
Those boundaries stay explicit instead of being hidden behind a generic database abstraction.
