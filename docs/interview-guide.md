# Interview guide

The design prioritizes correctness over throughput. `Decimal` avoids binary money errors; stable
hashes distinguish replay from conflicting reuse; provenance binds normalized records to bytes; and
atomic replacement prevents a partial tail. The main trade-off is rewriting the file on every batch.
The next architecture step is a transactional adapter while preserving the same domain contracts.

Reconciliation is deliberately pure and deterministic: input order cannot change the report. The
model rejects invalid accounting states at construction, while cross-record failures are
quarantined. Corrections are append-only lineage, not updates. The cost is that quarantine and
reports are not yet durably stored.
