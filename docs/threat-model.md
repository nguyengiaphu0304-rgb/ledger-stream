# Threat model

Protected properties are monetary precision, provenance, event uniqueness and ledger integrity.
Expected threats include malformed CSV, formula-like text, hash substitution, duplicate delivery,
conflicting IDs, truncated files and accidental sensitive logging. The core fails closed and never
logs payload fields. JSONL adapters do not defend against concurrent writers; no adapter defends
against a malicious host administrator, disk rollback or compromise of the original publisher.

The journal rejects zero, negative, unbalanced, mixed-currency and duplicate postings. Reconciliation
quarantines conflicting identifiers, missing sources and invalid correction graphs before bounded
persistence. It does not infer or fabricate missing accounting data.

Quarantine persistence rejects symlinks, malformed/noncanonical JSONL, conflicting identities and
unknown schema fields. Default limits are 10,000 records and 4 MiB. Fault-injection tests verify that
failures before atomic replace retain the prior bytes and clean temporary files. Remaining risks are
single-process coordination, filesystem/host compromise and lack of an authenticated source signature.

SQLite transactions protect against partial multi-table writes and coordinate local writers.
Startup rejects symlink paths, unversioned databases with existing tables, unsupported versions and
schema-column drift. Migration IDs reject changed source fingerprints. SQLite does not protect
against a malicious host, copied/rolled-back database files, disk exhaustion or an unauthenticated
source publisher.

Schema version 2 uses foreign keys for source events, correction targets and child ownership.
Domain reconstruction detects corrupted posting amounts, directions, order, balance or content hash.
The v1-to-v2 DDL migration is transactional and has rollback evidence. Residual threats include
malicious database administrators, disk rollback/exhaustion and unavailable backup recovery.

Backup creation rejects symlink and non-file destinations, validates the copied database before
replacement and preserves prior bytes under injected pre-replace failures. Quality evidence exposes
only counts, hashes and timings. Remaining threats include destination path races by a malicious local
user, filesystem semantics without durable rename, copied stale backups and untested real power loss.

Demo verification rejects symlinks, missing or extra files, schema/version drift and changed bytes.
Package verification rejects extra archives, unsafe traversal paths, non-regular archive members,
metadata drift and checksum mismatch. SHA-256 detects accidental or untrusted-mirror changes but is
not a publisher signature; artifact signing and verifiable build provenance remain residual risks.
