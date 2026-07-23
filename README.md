# Ledger Stream

Ledger Stream is an educational, auditable ingestion and reconciliation pipeline for synthetic
financial events. It turns provenance-bound CSV batches into balanced journals and transactional
SQLite state while making duplicate delivery safe, conflicts explicit, backups verifiable and
recovery measurable. It is not banking software, financial advice or a production trading system.

## What it demonstrates

- Strict, provenance-aware UTF-8 CSV ingestion with `Decimal` money.
- Exact idempotency, immutable identities and append-only correction lineage.
- Double-entry debit/credit invariants and deterministic reconciliation.
- Transactional SQLite persistence for events, journals, postings and quarantine evidence.
- Atomic validated backups, schema migrations, fault injection and privacy-safe quality reports.
- Reproducible synthetic demo and independently verified wheel/sdist packages.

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
ruff check src tests scripts
ruff format --check src tests scripts
mypy src tests scripts
pytest
python -m build
python -m pip check
pip-audit
python scripts/release_evidence.py --output release-evidence.json
python scripts/release_evidence.py --verify release-evidence.json
python scripts/demo.py --output demo-output
python scripts/demo.py --verify demo-output
python scripts/verify_release.py --dist dist --write-checksums
```

The demo creates a strict synthetic CSV, balanced journal entries, a transactional SQLite database,
a validated backup, `summary.md` and a hash-bound `manifest.json`. See
[`docs/demo.md`](docs/demo.md) for expected evidence and reproducibility details. All tests and
fixtures are synthetic, offline and MIT licensed.

## Architecture and design

`ingestion` validates provenance and creates immutable events. `journal` enforces double-entry
invariants and reconciliation policy. `sqlite_store` owns transaction, migration, quality and
backup boundaries. `demo`, `evidence` and `release` produce independently verifiable portfolio
evidence. Detailed decisions, threat boundaries and trade-offs live in [`docs/`](docs/).

## Release status

The source tree is a verified `v1.0.0` release candidate. CI builds and smoke-tests both wheel and
sdist on Python 3.11 and 3.12 and publishes workflow artifacts with SHA-256 checksums. A GitHub tag
or Release is not claimed until it is actually published and verified.

## Limitations

The project supports one strict CSV schema and local single-node operation. It does not provide
distributed consensus, FX conversion, authenticated publisher signatures, online schema upgrades,
remote backup retention, production telemetry or regulatory controls. SQLite concurrency tests and
timings are generous CI regression gates, not general hardware benchmarks or proof of real power-loss
durability.
