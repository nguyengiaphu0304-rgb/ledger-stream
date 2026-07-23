# ADR 006: Privacy-safe release evidence and atomic backup

## Decision

Use SQLite integrity checks, foreign-key checks and domain reconstruction as the data-quality gate.
Create backups with SQLite's online backup API into a same-directory temporary file, validate the
copy, fsync it and atomically replace the destination. Exercise this path with a deterministic
synthetic concurrent workload and generous runtime/size budgets in CI.

## Rationale

Row counts alone cannot detect broken hashes, unbalanced postings or relational corruption. Raw
payload evidence would create an unnecessary privacy boundary. Counts, logical hashes and integrity
status prove the expected invariants without exposing descriptions, accounts or monetary values.
Loose budgets catch accidental algorithmic or packaging regressions without pretending to measure
performance across hardware.

## Consequences

SQLite coordinates writers only on one local database and the backup is a local recovery primitive,
not disaster recovery. Atomic replacement depends on filesystem guarantees. Evidence timings vary by
runner and cannot support throughput claims. Authenticated publishers, remote backup retention,
online migrations and real power-loss testing remain future work.
