# Architecture

The pipeline separates the trust boundary into three modules. `ingestion` authenticates a byte
batch against provenance and converts the exact schema into domain objects. `model` owns canonical
money and event hashing. `store` validates the complete existing ledger before atomically replacing
it with an extended file. Network retrieval is deliberately outside the core.

The bounded JSONL adapters are single-writer. SQLite uses `BEGIN IMMEDIATE` and a busy timeout to
serialize local writers; it is not a distributed coordination mechanism.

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
accepts a new database, atomically upgrades a valid schema version 1, or validates schema version 2
against the exact expected tables and columns. A batch
uses `BEGIN IMMEDIATE`; conflicts or injected failures roll back every table. JSONL migration records
the SHA-256 of both source files under a caller-supplied migration ID, making exact replay a no-op and
source drift an error.

Schema version 2 adds normalized `journal_entries`, `entry_sources` and `postings`. Source-event and
correction foreign keys are enforced in the same transaction as new events and quarantine evidence.
Reads rebuild domain objects rather than trusting stored totals. A valid version-1 database upgrades
with transactional DDL; an injected pre-version failure restores the complete version-1 schema.

The evidence boundary runs SQLite integrity and foreign-key checks, then reconstructs stored domain
objects to validate hashes and accounting invariants. Backups use SQLite's online backup API into a
same-directory temporary database, validate the copy, fsync it and atomically replace the destination.
The synthetic evidence runner starts two independent local writers, restores a backup and enforces
generous CI regression budgets. Its timings are environment-specific gates, not product benchmarks.

The release boundary has two independent paths. `demo` rebuilds the supported workflow from a
deterministic synthetic CSV and binds count-only output to input, summary and logical-state hashes.
`release` treats wheel and sdist as untrusted archives, checking filenames, metadata, member paths,
member types and checksums before an isolated wheel smoke installation. Neither path publishes a tag
or release; publication remains a separately verified GitHub action.
