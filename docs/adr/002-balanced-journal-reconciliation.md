# ADR 002: Pure balanced journal reconciliation

## Decision

Represent journal entries as immutable, single-currency balanced postings and reconcile them with a
pure order-independent function. Reject invalid entry-local accounting states at construction.
Quarantine cross-record ambiguity using stable reason codes and content hashes. Preserve corrections
as new entries pointing to superseded entries.

## Rationale

Decimal balance invariants prevent rounding drift. A pure reconciliation boundary is easy to test,
replay and migrate to transactional storage. Append-only correction lineage supports auditability
without pretending the synthetic fixture is a complete accounting system.

## Consequences

FX and multi-currency entries require an explicit future design. Quarantine is currently returned in
memory and must be persisted atomically before production use. This is educational software, not
financial advice or production banking infrastructure.
