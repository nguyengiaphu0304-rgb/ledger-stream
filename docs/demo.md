# Reproducible demo

The demo is an offline, deterministic walkthrough of the supported local workflow. It uses two
MIT-licensed synthetic records and does not fetch, infer or reproduce real financial data.

```bash
python -m pip install -e '.[dev]'
python scripts/demo.py --output demo-output
python scripts/demo.py --verify demo-output
```

The output contains exactly:

- `synthetic-transactions.csv`: deterministic input with clearly synthetic identifiers.
- `summary.md`: a human-readable count-only result and scope statement.
- `manifest.json`: schema version, package version, counts and SHA-256 lineage.

Verification re-ingests the CSV through production code, rebuilds balanced journal entries, reruns
reconciliation, persists and backs up SQLite state, and compares the resulting logical hashes. It
also rejects missing or extra files, symlinks, malformed manifests, version drift and changed bytes.

The manifest deliberately excludes descriptions, account references and monetary values. The input
CSV contains synthetic values so developers can inspect the parser contract.

## What this proves

- The documented happy path is executable without network access.
- Source and restored SQLite state are logically identical.
- Demo evidence is bound to the exact input and summary bytes.
- Package version and evidence schema cannot silently drift.

It does not prove compatibility with arbitrary upstream schemas, real bank integrations,
distributed operation, production throughput or recovery after physical storage failure.
