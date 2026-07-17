# Interview guide

The design prioritizes correctness over throughput. `Decimal` avoids binary money errors; stable
hashes distinguish replay from conflicting reuse; provenance binds normalized records to bytes; and
atomic replacement prevents a partial tail. The main trade-off is rewriting the file on every batch.
The next architecture step is a transactional adapter while preserving the same domain contracts.

Reconciliation is deliberately pure and deterministic: input order cannot change the report. The
model rejects invalid accounting states at construction, while cross-record failures are
quarantined. Corrections are append-only lineage, not updates. The cost is that quarantine and
reports remain local single-writer artifacts rather than transactional database records.

The quarantine adapter deliberately rewrites a bounded canonical file. This makes corruption checks,
idempotency and crash behavior observable without a database. Fault hooks prove pre-replace recovery
while privacy-safe metrics expose operational volume. The trade-off remains single-writer throughput;
v1.0 should move the same contracts behind a transactional adapter.

The SQLite boundary demonstrates why a transaction matters: accepted events and their quarantine
evidence either commit together or remain completely absent. `BEGIN IMMEDIATE` provides local writer
coordination, while exact schema checks and migration fingerprints make compatibility explicit. The
trade-off is intentionally visible: events/quarantine are transactional now, but journal postings
still require a schema and migration design before the adapter can satisfy the full v1.0 roadmap.
