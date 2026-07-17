# Threat model

Protected properties are monetary precision, provenance, event uniqueness and ledger integrity.
Expected threats include malformed CSV, formula-like text, hash substitution, duplicate delivery,
conflicting IDs, truncated files and accidental sensitive logging. The core fails closed and never
logs payload fields. It does not defend against a malicious host administrator, concurrent writers,
disk rollback or compromise of the original publisher.

The journal rejects zero, negative, unbalanced, mixed-currency and duplicate postings. Reconciliation
quarantines conflicting identifiers, missing sources and invalid correction graphs. Its residual
risks include in-memory-only quarantine, unbounded input size and no external source signature.
