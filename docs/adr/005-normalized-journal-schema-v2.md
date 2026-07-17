# ADR 005: Normalized journal schema version 2

## Decision

Persist journal headers, ordered source-event lineage and ordered postings in separate SQLite tables.
Use foreign keys for event, entry and correction lineage. Reconstruct every read through the domain
model and compare its canonical content hash. Upgrade a valid version-1 database by creating all
three tables and advancing `user_version` inside one transaction.

## Rationale

A JSON blob would preserve bytes but hide accounting relationships from database constraints.
Normalized rows make ordering, source lineage and correction targets explicit while the domain
constructor remains the authority for positive Decimal, currency and debit/credit balance rules.
Transactional DDL prevents a half-upgraded database from being accepted.

## Consequences

The adapter has more joins and schema surface than opaque JSON storage. SQLite coordinates local
writers but is not a distributed ledger, and the v1-to-v2 upgrade is offline. Production telemetry,
authenticated publishers, backup/restore operations and future online migrations remain out of scope.
