# Data model

Schema v1 requires `event_id`, timezone-aware `occurred_at`, opaque `account_ref`, canonical decimal
`amount`, three-letter uppercase `currency`, and `description`. The content hash covers every field
using sorted compact UTF-8 JSON. Provenance covers the source URL, license, retrieval timestamp,
schema version and hash of the original batch.
