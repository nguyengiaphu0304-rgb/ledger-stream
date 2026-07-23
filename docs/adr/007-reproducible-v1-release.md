# ADR-007: Reproducible v1 release boundary

## Status

Accepted.

## Decision

The v1 candidate includes a deterministic synthetic demo and a fail-closed distribution verifier.
Demo verification reruns production ingestion, journaling, reconciliation, SQLite persistence and
backup recovery. Distribution verification requires exactly one wheel, one sdist and a checksum
file; validates names and metadata; rejects unsafe archive members; and performs an isolated wheel
smoke installation.

Package metadata is the authoritative version source exposed at runtime through
`importlib.metadata`.

## Consequences

Portfolio evidence is reproducible and does not depend on live providers or private data. Release
automation is stricter and slightly slower because it rebuilds domain state and creates an isolated
environment. The verifier does not establish artifact signing, supply-chain provenance, production
readiness or behavior under physical storage failure.
