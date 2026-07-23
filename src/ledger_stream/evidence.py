from __future__ import annotations

import json
import platform
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter
from typing import Any

from .journal import Direction, JournalEntry, Posting
from .model import LedgerEvent, Money
from .sqlite_store import DataQualityReport, SQLiteStore


class EvidenceError(ValueError):
    """Raised when release evidence is incomplete, stale, or outside its regression budgets."""


_SCHEMA = "ledger-stream.release-evidence.v1"
_HASH = re.compile(r"^[0-9a-f]{64}$")
_TOP_LEVEL = {
    "budgets",
    "data_quality",
    "environment",
    "generated_at",
    "measurements",
    "recovery_quality",
    "schema_version",
    "workload",
}
_QUALITY_FIELDS = {
    "events",
    "foreign_key_violations",
    "integrity_check",
    "journal_entries",
    "logical_sha256",
    "postings",
    "quarantine_items",
    "schema_version",
}


def _event(writer: int, index: int) -> LedgerEvent:
    identity = f"writer-{writer:02d}-event-{index:06d}"
    return LedgerEvent(
        event_id=identity,
        occurred_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        account_ref=f"synthetic-source-{writer:02d}",
        money=Money(Decimal("12.34"), "USD"),
        description="Synthetic release-evidence event",
    )


def _entry(writer: int, index: int, event: LedgerEvent) -> JournalEntry:
    return JournalEntry(
        entry_id=f"writer-{writer:02d}-entry-{index:06d}",
        occurred_at=event.occurred_at,
        source_event_ids=(event.event_id,),
        postings=(
            Posting(
                f"synthetic-cash-{writer:02d}",
                Direction.DEBIT,
                Money(Decimal("12.34"), "USD"),
            ),
            Posting(
                f"synthetic-revenue-{writer:02d}",
                Direction.CREDIT,
                Money(Decimal("12.34"), "USD"),
            ),
        ),
    )


def _quality_dict(report: DataQualityReport) -> dict[str, int | str]:
    return report.as_dict()


def generate_release_evidence(
    output: Path,
    *,
    writers: int = 2,
    events_per_writer: int = 250,
) -> dict[str, Any]:
    if writers < 2 or writers > 8:
        raise EvidenceError("writers must be between 2 and 8")
    if events_per_writer < 1 or events_per_writer > 10_000:
        raise EvidenceError("events_per_writer must be between 1 and 10000")

    with TemporaryDirectory(prefix="ledger-stream-evidence-") as directory:
        root = Path(directory)
        database = root / "ledger.sqlite3"
        backup = root / "ledger.backup.sqlite3"
        SQLiteStore(database)
        barrier = Barrier(writers)

        def write_batch(writer: int) -> None:
            events = tuple(_event(writer, index) for index in range(events_per_writer))
            entries = tuple(_entry(writer, index, event) for index, event in enumerate(events))
            barrier.wait(timeout=10)
            SQLiteStore(database).apply(events, (), entries=entries)

        write_start = perf_counter()
        with ThreadPoolExecutor(max_workers=writers) as executor:
            tuple(executor.map(write_batch, range(writers)))
        concurrent_write_ms = round((perf_counter() - write_start) * 1000, 3)

        store = SQLiteStore(database)
        data_quality = store.data_quality_report()
        recovery_start = perf_counter()
        recovery_quality = store.backup_to(backup)
        restored_quality = SQLiteStore(backup).data_quality_report()
        backup_recovery_ms = round((perf_counter() - recovery_start) * 1000, 3)
        if recovery_quality != data_quality or restored_quality != data_quality:
            raise EvidenceError("backup recovery does not match source logical state")

        document: dict[str, Any] = {
            "budgets": {
                "backup_recovery_ms": 5_000,
                "concurrent_write_ms": 10_000,
                "database_bytes": 16 * 1024 * 1024,
            },
            "data_quality": _quality_dict(data_quality),
            "environment": {
                "implementation": platform.python_implementation(),
                "platform": platform.system(),
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
            },
            "generated_at": datetime.now(UTC).isoformat(),
            "measurements": {
                "backup_recovery_ms": backup_recovery_ms,
                "concurrent_write_ms": concurrent_write_ms,
                "database_bytes": database.stat().st_size,
            },
            "recovery_quality": _quality_dict(restored_quality),
            "schema_version": _SCHEMA,
            "workload": {
                "events_per_writer": events_per_writer,
                "postings_per_entry": 2,
                "synthetic": True,
                "writers": writers,
            },
        }
        verify_release_evidence(document)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return document


def _require_object(value: object, name: str, fields: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        raise EvidenceError(f"{name} fields do not match the evidence schema")
    return value


def _require_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise EvidenceError(f"{name} must be a non-negative integer")
    return value


def _verify_quality(value: object, name: str) -> dict[str, Any]:
    quality = _require_object(value, name, _QUALITY_FIELDS)
    for field in _QUALITY_FIELDS - {"integrity_check", "logical_sha256"}:
        _require_int(quality[field], f"{name}.{field}")
    if quality["schema_version"] != 2:
        raise EvidenceError(f"{name}.schema_version must be 2")
    if quality["integrity_check"] != "ok" or quality["foreign_key_violations"] != 0:
        raise EvidenceError(f"{name} failed database integrity checks")
    if not isinstance(quality["logical_sha256"], str) or not _HASH.fullmatch(
        quality["logical_sha256"]
    ):
        raise EvidenceError(f"{name}.logical_sha256 must be lowercase SHA-256")
    return quality


def verify_release_evidence(document: object) -> None:
    evidence = _require_object(document, "evidence", _TOP_LEVEL)
    if evidence["schema_version"] != _SCHEMA:
        raise EvidenceError("unsupported evidence schema_version")
    if not isinstance(evidence["generated_at"], str):
        raise EvidenceError("generated_at must be an ISO 8601 string")
    try:
        generated_at = datetime.fromisoformat(evidence["generated_at"])
    except ValueError as error:
        raise EvidenceError("generated_at must be valid ISO 8601") from error
    if generated_at.tzinfo is None:
        raise EvidenceError("generated_at must be timezone-aware")
    age = datetime.now(UTC) - generated_at.astimezone(UTC)
    if age < -timedelta(minutes=5) or age > timedelta(hours=24):
        raise EvidenceError("generated_at is outside the accepted freshness window")

    environment = _require_object(
        evidence["environment"],
        "environment",
        {"implementation", "platform", "python", "sqlite"},
    )
    if any(not isinstance(value, str) or not value for value in environment.values()):
        raise EvidenceError("environment fields must be non-empty strings")

    workload = _require_object(
        evidence["workload"],
        "workload",
        {"events_per_writer", "postings_per_entry", "synthetic", "writers"},
    )
    writers = _require_int(workload["writers"], "workload.writers")
    events_per_writer = _require_int(workload["events_per_writer"], "workload.events_per_writer")
    if writers < 2 or workload["postings_per_entry"] != 2 or workload["synthetic"] is not True:
        raise EvidenceError("workload does not prove concurrent synthetic balanced writes")

    budgets = _require_object(
        evidence["budgets"],
        "budgets",
        {"backup_recovery_ms", "concurrent_write_ms", "database_bytes"},
    )
    measurements = _require_object(
        evidence["measurements"],
        "measurements",
        {"backup_recovery_ms", "concurrent_write_ms", "database_bytes"},
    )
    for field in budgets:
        budget = _require_int(budgets[field], f"budgets.{field}")
        measurement = measurements[field]
        if isinstance(measurement, bool) or not isinstance(measurement, (int, float)):
            raise EvidenceError(f"measurements.{field} must be numeric")
        if measurement < 0 or measurement > budget:
            raise EvidenceError(f"measurements.{field} exceeds its regression budget")

    quality = _verify_quality(evidence["data_quality"], "data_quality")
    recovery = _verify_quality(evidence["recovery_quality"], "recovery_quality")
    expected_entries = writers * events_per_writer
    if quality["events"] != expected_entries or quality["journal_entries"] != expected_entries:
        raise EvidenceError("data-quality counts do not match the concurrent workload")
    if quality["postings"] != expected_entries * 2 or quality["quarantine_items"] != 0:
        raise EvidenceError("data-quality posting or quarantine counts are unexpected")
    if recovery != quality:
        raise EvidenceError("recovery quality does not match source quality")


def verify_release_evidence_file(path: Path) -> None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise EvidenceError("evidence file is not valid UTF-8 JSON") from error
    verify_release_evidence(document)
