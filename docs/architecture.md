# Architecture

The pipeline separates the trust boundary into three modules. `ingestion` authenticates a byte
batch against provenance and converts the exact schema into domain objects. `model` owns canonical
money and event hashing. `store` validates the complete existing ledger before atomically replacing
it with an extended file. Network retrieval is deliberately outside the core.

The first release is single-writer. Multi-process locking and database adapters are future work.

`journal` is a pure domain layer. It validates positive postings, exact single-currency balance and
immutable correction lineage. Reconciliation sorts externally visible identifiers, treats exact
redelivery as a duplicate, and quarantines conflicting IDs, late events and broken correction
graphs with stable reason codes. Reports contain counts, IDs and hashes, never payload descriptions.

`quarantine` is a single-writer persistence adapter with an exact schema and canonical sort order.
It validates the complete prior file, merges by item identity, enforces record/byte limits and writes
through a same-directory temporary file followed by flush, fsync and atomic replace. Explicit fault
hooks cover temporary creation, post-flush and pre-replace recovery boundaries. They are test seams,
not production retry controls.

`sqlite_store` is the transactional boundary for ledger events and quarantine evidence. Startup
accepts only a new database or schema version 1 with the exact expected tables and columns. A batch
uses `BEGIN IMMEDIATE`; conflicts or injected failures roll back every table. JSONL migration records
the SHA-256 of both source files under a caller-supplied migration ID, making exact replay a no-op and
source drift an error. Journal entry persistence remains deliberately outside this milestone.
