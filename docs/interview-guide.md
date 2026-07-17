# Interview guide

The design prioritizes correctness over throughput. `Decimal` avoids binary money errors; stable
hashes distinguish replay from conflicting reuse; provenance binds normalized records to bytes; and
atomic replacement prevents a partial tail. The main trade-off is rewriting the file on every batch.
The next architecture step is a transactional adapter while preserving the same domain contracts.
