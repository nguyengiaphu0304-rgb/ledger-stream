from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from ledger_stream import (
    BatchProvenance,
    IngestionError,
    LedgerCorruptionError,
    Money,
    ValidationError,
    append_events,
    ingest_csv,
    read_ledger,
)

FIXTURE = Path(__file__).parent / "fixtures" / "transactions.csv"
NOW = datetime(2026, 2, 1, tzinfo=UTC)


def provenance(raw: bytes, **changes: object) -> BatchProvenance:
    values = {
        "source_url": "https://example.test/synthetic-transactions.csv",
        "license_note": "MIT synthetic fixture",
        "retrieved_at": datetime(2026, 1, 4, tzinfo=UTC),
        "schema_version": 1,
        "sha256": sha256(raw).hexdigest(),
    }
    values.update(changes)
    return BatchProvenance(**values)  # type: ignore[arg-type]


def test_ingests_fixture_and_preserves_decimal_values() -> None:
    raw = FIXTURE.read_bytes()
    events = ingest_csv(raw, provenance(raw), now=NOW)
    assert [event.event_id for event in events] == ["evt-001", "evt-002"]
    assert events[0].money.canonical_amount() == "125.50"


@pytest.mark.parametrize("amount", ["1,000.00", " 1.00", "NaN", "Infinity", "1.001"])
def test_rejects_unsafe_money(amount: str) -> None:
    with pytest.raises(ValidationError):
        Money.parse(amount, "CAD")


@pytest.mark.parametrize("amount", [float("nan"), 1.0, Decimal("NaN"), Decimal("1.001")])
def test_money_constructor_cannot_bypass_decimal_invariants(amount: object) -> None:
    with pytest.raises(ValidationError):
        Money(amount, "CAD")  # type: ignore[arg-type]


def test_rejects_hash_and_future_timestamp() -> None:
    raw = FIXTURE.read_bytes()
    with pytest.raises(IngestionError, match="SHA-256"):
        ingest_csv(raw, provenance(raw, sha256="0" * 64), now=NOW)
    with pytest.raises(IngestionError, match="future"):
        ingest_csv(raw, provenance(raw, retrieved_at=NOW + timedelta(seconds=1)), now=NOW)


def test_append_is_idempotent_and_conflicts_fail_closed(tmp_path: Path) -> None:
    raw = FIXTURE.read_bytes()
    events = ingest_csv(raw, provenance(raw), now=NOW)
    ledger = tmp_path / "ledger.jsonl"
    assert append_events(ledger, events).inserted == 2
    assert append_events(ledger, events).duplicates == 2
    changed = type(events[0])(
        events[0].event_id,
        events[0].occurred_at,
        events[0].account_ref,
        Money.parse("999.00", "CAD"),
        events[0].description,
    )
    with pytest.raises(LedgerCorruptionError, match="conflicting"):
        append_events(ledger, [changed])
    assert read_ledger(ledger) == events


def test_corrupt_tail_fails_closed(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text('{"partial":', encoding="utf-8")
    with pytest.raises(LedgerCorruptionError):
        read_ledger(ledger)
