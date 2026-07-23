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
schema-version trade-off is intentionally visible: adding normalized journal lineage requires an
offline v1-to-v2 migration and more joins.

Journal storage is normalized instead of a JSON blob so foreign keys can enforce event and correction
lineage. The database does not calculate accounting truth: reads reconstruct `JournalEntry`, causing
the domain model to re-check positive Decimal postings, one currency and exact balance. This keeps a
single invariant authority while still gaining relational integrity and atomic multi-table writes.

The release gate separates evidence from claims. A deterministic synthetic workload exercises two
local writers, full logical reads and backup restoration. Timings use deliberately loose budgets to
catch major regressions, not to advertise throughput. Quality reports contain counts and hashes only.
This demonstrates local correctness and recoverability while leaving distributed coordination,
online migration and real power-loss testing explicitly outside scope.

The v1 release candidate distinguishes reproducibility from packaging safety. The demo is
deterministic because its input and human-readable result are fixed and hash-bound. Built archives
are verified rather than claimed byte-for-byte reproducible because standard build timestamps can
vary. An isolated wheel import proves installability while strict archive inspection limits common
path-traversal and metadata-drift failures. Publisher signing is intentionally left as a visible
future control.
