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
