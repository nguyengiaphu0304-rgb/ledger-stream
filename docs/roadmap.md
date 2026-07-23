# Roadmap

## v0.1 trustworthy ingestion

- [x] Provenance and schema validation
- [x] Decimal money and canonical event hashes
- [x] Idempotent, conflict-aware atomic local ledger
- [x] Synthetic offline fixtures and CI

## v0.2 reconciliation and observability

- [x] Balanced journal model and deterministic reconciliation reports
- [x] Late-arrival, correction and quarantine policies
- [x] Structured operational metrics and failure injection

## v1.0 portfolio release

- [x] Transactional storage adapter and migration contract
  - [x] Atomic SQLite events/quarantine storage and fingerprinted JSONL migration
  - [x] Journal/posting persistence and forward schema migration
- [x] Performance, recovery and data-quality evidence
- [x] Release notes, reproducible demo and verified package candidate
- [ ] Publish and independently verify the `v1.0.0` tag and GitHub Release
