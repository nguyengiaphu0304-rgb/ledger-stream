# Data model

Schema v1 requires `event_id`, timezone-aware `occurred_at`, opaque `account_ref`, canonical decimal
`amount`, three-letter uppercase `currency`, and `description`. The content hash covers every field
using sorted compact UTF-8 JSON. Provenance covers the source URL, license, retrieval timestamp,
schema version and hash of the original batch.

A journal entry has an immutable ID, timezone-aware timestamp, source event IDs and at least two
postings. Each posting has an account reference, debit/credit direction and positive Decimal money.
All postings use one currency and debits must equal credits exactly. A correction points to an
earlier entry and records a non-blank reason; reconciliation supersedes rather than deletes it.

Quarantine records contain only an item ID, stable reason code and content hash. Current reasons
cover conflicting event IDs, duplicate entry IDs, unknown source events, orphan corrections,
correction cycles and events after the reconciliation cutoff.

Persisted quarantine schema v1 contains exactly `schema_version`, `item_id`, `reason` and
`content_hash`. Records are newline-delimited canonical JSON ordered by ID, reason and hash. Write
metrics contain exactly `duplicates`, `inserted`, `persisted_bytes` and `total_records` integers.

SQLite schema version 2 stores ledger event fields using canonical ISO 8601 timestamps and decimal
text, plus the verified content hash. Quarantine rows preserve the same three-field evidence model.
Migration rows contain only a canonical migration ID and SHA-256 fingerprints for the ledger and
quarantine source files. Journal headers reference an optional correction target; ordered source rows
reference events; ordered posting rows store account, direction, decimal amount and currency. The
transaction metric schema contains six integer insert/duplicate counts.

Release evidence schema `ledger-stream.release-evidence.v1` contains only environment versions,
synthetic workload sizes, timings, regression budgets, database counts, integrity status and logical
SHA-256. It excludes descriptions, account references, monetary values and source media. Source and
recovery quality reports must match exactly.
