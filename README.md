# Ledger Stream

Ledger Stream is an educational, auditable ingestion pipeline for synthetic financial
transactions. It converts strict CSV inputs into a checksummed append-only JSONL ledger while
making duplicate delivery safe and conflicting identifiers explicit. It is not banking software
and does not process real customer data.

## Trust boundaries

- Money is parsed as `Decimal`; binary floating point is rejected.
- Every batch records source, license, retrieval time, schema version and SHA-256.
- Exact redelivery is idempotent. Reusing an event ID with different content fails closed.
- CSV headers are exact and timestamps must be timezone-aware and not in the future.
- Persistence validates the existing ledger before an atomic replace.
- Journal entries require positive Decimal postings that balance exactly in one currency.
- Reconciliation is order-independent, quarantines ambiguous lineage and preserves corrections.
- Quarantine JSONL is canonical, bounded, conflict-safe and atomically replaced after fsync.
- Structured write metrics contain counts and byte size, never transaction payload fields.
- SQLite persists events, normalized journal postings and quarantine evidence in one transaction.
- Quality reports run SQLite integrity checks and reconstruct every domain object without payload logs.
- Atomic backups are validated before replacement; synthetic CI evidence exercises concurrent writers.
- JSONL migration IDs bind to SHA-256 fingerprints and reject changed source bytes on replay.
- Logs contain counts and event hashes, never raw descriptions or account references.

## Setup and verification

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
ruff check src tests
ruff format --check src tests
mypy src
pytest
python -m build
python -m pip check
pip-audit
python scripts/release_evidence.py --output release-evidence.json
python scripts/release_evidence.py --verify release-evidence.json
```

The tests and fixtures are synthetic, offline and MIT licensed. See `docs/` for architecture,
data model, threat model, roadmap and interview trade-offs.

## Limitations

The current milestone supports one strict CSV schema, local JSONL persistence, transactional SQLite
events/journals/quarantine and deterministic reconciliation. It does not provide distributed
services, FX conversion, authenticated source signatures, online schema upgrades or production
telemetry export. Evidence timings are generous CI regression gates, not general hardware benchmarks.
