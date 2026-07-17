# Threat model

Protected properties are monetary precision, provenance, event uniqueness and ledger integrity.
Expected threats include malformed CSV, formula-like text, hash substitution, duplicate delivery,
conflicting IDs, truncated files and accidental sensitive logging. The core fails closed and never
logs payload fields. It does not defend against a malicious host administrator, concurrent writers,
disk rollback or compromise of the original publisher.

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
