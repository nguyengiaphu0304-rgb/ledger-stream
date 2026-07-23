from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .ingestion import BatchProvenance, ingest_csv
from .journal import Direction, JournalEntry, Posting, reconcile
from .model import LedgerEvent, Money
from .sqlite_store import SQLiteStore


class DemoError(ValueError):
    """Raised when reproducible demo evidence is incomplete or inconsistent."""


_SCHEMA = "ledger-stream.demo.v1"
_FILES = {"manifest.json", "summary.md", "synthetic-transactions.csv"}
_CSV_ROWS = (
    (
        "demo-event-001",
        "2026-01-02T03:04:00+00:00",
        "synthetic-source-a",
        "12.34",
        "USD",
        "Synthetic invoice",
    ),
    (
        "demo-event-002",
        "2026-01-02T03:05:00+00:00",
        "synthetic-source-b",
        "56.78",
        "USD",
        "Synthetic receipt",
    ),
)


def _csv_bytes() -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(("event_id", "occurred_at", "account_ref", "amount", "currency", "description"))
    writer.writerows(_CSV_ROWS)
    return output.getvalue().encode("utf-8")


def _entry(event: LedgerEvent) -> JournalEntry:
    return JournalEntry(
        entry_id=event.event_id.replace("event", "entry"),
        occurred_at=event.occurred_at,
        source_event_ids=(event.event_id,),
        postings=(
            Posting(
                "synthetic-clearing",
                Direction.DEBIT,
                Money(Decimal(event.money.canonical_amount()), event.money.currency),
            ),
            Posting(
                "synthetic-offset",
                Direction.CREDIT,
                Money(Decimal(event.money.canonical_amount()), event.money.currency),
            ),
        ),
    )


def _summary(manifest: dict[str, Any]) -> str:
    counts = manifest["counts"]
    return (
        "# Ledger Stream reproducible demo\n\n"
        "This offline demonstration uses only synthetic records. It proves strict ingestion, "
        "balanced journaling, deterministic reconciliation, transactional SQLite persistence, "
        "and logical backup recovery. It does not prove production or distributed readiness.\n\n"
        f"- Events ingested: {counts['events']}\n"
        f"- Balanced journal entries: {counts['journal_entries']}\n"
        f"- Postings persisted: {counts['postings']}\n"
        f"- Matched events: {counts['matched_events']}\n"
        f"- Quarantined items: {counts['quarantined_items']}\n"
        f"- Source/recovery logical state equal: {str(manifest['recovery_equal']).lower()}\n"
    )


def _manifest(csv_content: bytes, root: Path) -> dict[str, Any]:
    provenance = BatchProvenance(
        source_url="https://example.invalid/ledger-stream/synthetic-demo.csv",
        license_note="MIT-licensed synthetic fixture",
        retrieved_at=datetime(2026, 1, 2, tzinfo=UTC),
        schema_version=1,
        sha256=sha256(csv_content).hexdigest(),
    )
    events = ingest_csv(
        csv_content,
        provenance,
        now=datetime(2026, 1, 3, tzinfo=UTC),
    )
    entries = tuple(_entry(event) for event in events)
    report = reconcile(events, entries, cutoff=datetime(2026, 1, 3, tzinfo=UTC))
    store = SQLiteStore(root / "demo.sqlite3")
    store.apply(events, report.quarantined, entries=entries)
    source_quality = store.data_quality_report()
    recovery_quality = store.backup_to(root / "demo.backup.sqlite3")
    if source_quality != recovery_quality:
        raise DemoError("backup recovery does not match the source logical state")
    return {
        "counts": {
            "events": source_quality.events,
            "journal_entries": source_quality.journal_entries,
            "matched_events": len(report.matched_event_ids),
            "postings": source_quality.postings,
            "quarantined_items": source_quality.quarantine_items,
        },
        "package_version": version("ledger-stream"),
        "recovery_equal": True,
        "recovery_logical_sha256": recovery_quality.logical_sha256,
        "schema_version": _SCHEMA,
        "source_logical_sha256": source_quality.logical_sha256,
        "synthetic": True,
        "synthetic_csv_sha256": sha256(csv_content).hexdigest(),
    }


def generate_demo(output: Path) -> dict[str, Any]:
    if output.is_symlink():
        raise DemoError("demo output cannot be a symbolic link")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise DemoError("demo output directory must be empty")
    csv_content = _csv_bytes()
    with TemporaryDirectory(prefix="ledger-stream-demo-") as directory:
        manifest = _manifest(csv_content, Path(directory))
    summary = _summary(manifest).encode("utf-8")
    manifest["summary_sha256"] = sha256(summary).hexdigest()
    (output / "synthetic-transactions.csv").write_bytes(csv_content)
    (output / "summary.md").write_bytes(summary)
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    verify_demo(output)
    return manifest


def _load_manifest(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DemoError("manifest is not valid UTF-8 JSON") from error
    fields = {
        "counts",
        "package_version",
        "recovery_equal",
        "recovery_logical_sha256",
        "schema_version",
        "source_logical_sha256",
        "summary_sha256",
        "synthetic",
        "synthetic_csv_sha256",
    }
    if not isinstance(value, dict) or set(value) != fields:
        raise DemoError("manifest fields do not match the demo schema")
    return value


def verify_demo(output: Path) -> None:
    if output.is_symlink() or not output.is_dir():
        raise DemoError("demo output must be a regular directory")
    if {path.name for path in output.iterdir()} != _FILES:
        raise DemoError("demo output file set does not match the contract")
    if any(path.is_symlink() or not path.is_file() for path in output.iterdir()):
        raise DemoError("demo outputs must be regular files")
    manifest = _load_manifest(output / "manifest.json")
    if (
        manifest["schema_version"] != _SCHEMA
        or manifest["synthetic"] is not True
        or manifest["package_version"] != version("ledger-stream")
    ):
        raise DemoError("demo schema, synthetic marker, or package version is invalid")
    csv_content = (output / "synthetic-transactions.csv").read_bytes()
    summary = (output / "summary.md").read_bytes()
    if sha256(csv_content).hexdigest() != manifest["synthetic_csv_sha256"]:
        raise DemoError("synthetic CSV SHA-256 mismatch")
    if sha256(summary).hexdigest() != manifest["summary_sha256"]:
        raise DemoError("summary SHA-256 mismatch")
    with TemporaryDirectory(prefix="ledger-stream-demo-verify-") as directory:
        expected = _manifest(csv_content, Path(directory))
    for field in expected:
        if manifest[field] != expected[field]:
            raise DemoError(f"demo manifest mismatch: {field}")
    if summary.decode("utf-8") != _summary(expected):
        raise DemoError("demo summary does not match the verified manifest")
